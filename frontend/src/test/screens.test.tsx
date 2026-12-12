import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { tokens } from "../lib/api";
import { AuthProvider } from "../lib/auth";
import { fakeApi, respond } from "./server";

vi.mock("../components/Hero3D", () => ({ default: () => null })); // WebGL does not exist in jsdom

beforeEach(() => {
  // jsdom has no IntersectionObserver; the hotel page animates sections into view with it
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
});

afterEach(() => {
  cleanup();
  tokens.set(null);
});

const me = (permissions: string[], extra = {}) => ({
  id: "u1", email: "s@x.test", full_name: "Sam Staff", tenant: "demo", branch: null, role: "custom", permissions,
  is_platform_admin: false, must_change_password: false, ...extra,
});

const booking = {
  id: "r1", reference: "BK-ABC", guest_name: "Jane", status: "confirmed", check_in: "2000-01-01", check_out: "2099-01-01",
  nights: 2, currency: "SLE", total: "200.00", amount_paid: "50.00", balance: "150.00", cancellation_fee: "0.00",
  allocations: [{ id: "a1", room_number: "101", price_per_night: "100.00", is_active: true }],
};

function open(path: string) {
  tokens.set({ access: "a" });
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

const shell = { "GET notifications/unread-count/": { unread: 0 }, "POST notifications/ws-ticket/": () => new Response("", { status: 503 }) };

describe("sign-in", () => {
  it("sends a signed-out visitor to the sign-in page and signs them in", async () => {
    const calls = fakeApi({
      ...shell,
      "POST auth/login/": { access: "a" },
      "GET auth/me/": me([]),
      "GET dashboard/": { cards: [] },
      "GET auth/google/config/": { client_id: "" },
    });
    render(
      <MemoryRouter initialEntries={["/app"]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/email/i), "s@x.test");
    await user.type(screen.getByLabelText(/password/i), "secret-value");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findAllByText("Sam Staff");
    expect(calls.find((c) => c.path === "auth/login/")!.body).toMatchObject({ email: "s@x.test", tenant: "" });
  });

  it("forces a temporary password to be changed before anything else", async () => {
    fakeApi({ "GET auth/me/": me(["reservations.view"], { must_change_password: true }) });
    open("/app/reservations");
    expect(await screen.findByText("Choose a new password")).toBeTruthy();
  });
});

describe("module screens", () => {
  const rooms = { results: [{ id: "x1", number: "101", status: "available", images: [] }] };

  it("shows only the actions the person is allowed to use", async () => {
    fakeApi({ ...shell, "GET auth/me/": me(["rooms.view"]), "GET rooms/": rooms });
    open("/app/rooms");
    await screen.findByText("101");
    expect(screen.queryByRole("button", { name: "New" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Set status" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
  });

  it("runs a row action with the chosen values", async () => {
    const calls = fakeApi({
      ...shell,
      "GET auth/me/": me(["rooms.view", "rooms.set_status"]),
      "GET rooms/": rooms,
      "POST rooms/x1/set-status/": {},
    });
    open("/app/rooms");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Set status" }));
    await user.selectOptions(screen.getByRole("combobox"), "dirty");
    await user.click(screen.getAllByRole("button", { name: "Set status" }).at(-1)!);
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.path.startsWith("rooms/"))?.body).toEqual({ status: "dirty" }));
  });
});

describe("a booking at the front desk", () => {
  const routes = {
    ...shell,
    "GET auth/me/": me(["reservations.view", "reservations.manage", "checkin.manage", "payments.record_cash"]),
    "GET reservations/": { results: [booking] },
    "GET reservations/r1/": booking,
    "GET folios/": { results: [] },
    "POST payments/": {},
    "POST stays/r1/check-in/": {},
    "GET reservations/r1/cancellation-quote/": { currency: "SLE", fee: "25.00", refundable: "25.00" },
  };
  const pick = async () => {
    const user = userEvent.setup();
    await user.click(await screen.findByText("BK-ABC"));
    await screen.findByRole("button", { name: "Check in" });
    return user;
  };

  it("checks the guest in", async () => {
    const calls = fakeApi(routes);
    open("/app/reservations");
    const user = await pick();
    await user.click(screen.getByRole("button", { name: "Check in" }));
    expect(await screen.findByText("Guest checked in.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.path === "stays/r1/check-in/")).toBe(true);
  });

  it("records a payment with an idempotency key", async () => {
    const calls = fakeApi(routes);
    open("/app/reservations");
    const user = await pick();
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await user.type(screen.getByLabelText(/amount/i), "150");
    await user.selectOptions(screen.getByLabelText(/method/i), "cash");
    await user.click(screen.getAllByRole("button", { name: "Record payment" }).at(-1)!);
    expect(await screen.findByText("Payment recorded.")).toBeTruthy();
    const sent = calls.find((c) => c.method === "POST" && c.path === "payments/")!.body;
    expect(sent).toMatchObject({ reservation: "r1", amount: "150", method: "cash" });
    expect(sent.idempotency_key).toBeTruthy();
  });

  it("downloads the invoice", async () => {
    const calls = fakeApi({ ...routes, "GET reservations/r1/invoice/": () => new Response("pdf") });
    URL.createObjectURL = () => "blob:x";
    URL.revokeObjectURL = () => {};
    open("/app/reservations");
    const user = await pick();
    await user.click(screen.getByRole("button", { name: "Invoice" }));
    await waitFor(() => expect(calls.some((c) => c.path === "reservations/r1/invoice/")).toBe(true));
  });

  it("shows the fee before cancelling", async () => {
    fakeApi(routes);
    open("/app/reservations");
    const user = await pick();
    await user.click(screen.getByRole("button", { name: "Cancel booking" }));
    expect(await screen.findByText(/Fee under hotel policy/)).toBeTruthy();
    expect(screen.queryByLabelText(/Waive the fee/)).toBeNull(); // needs payments.refund
  });
});

describe("guest pages", () => {
  it("registers and then verifies the emailed code", async () => {
    const calls = fakeApi({
      "GET public/hotels/demo/": { name: "Demo Hotel", currency: "SLE", city: "Freetown" },
      "GET public/hotels/demo/offers/": [],
      "GET public/hotels/demo/packages/": [],
      "GET public/hotels/demo/venues/": [],
      "GET public/hotels/demo/reviews/": { summary: {}, reviews: [] },
      "POST public/hotels/demo/register/": { detail: "sent" },
    });
    render(
      <MemoryRouter initialEntries={["/hotels/demo"]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole("link", { name: "Register" }));
    await user.type(await screen.findByLabelText(/full name/i), "Nia Guest");
    await user.type(document.querySelector('input[type="email"]')!, "nia@x.test");
    await user.type(document.querySelector('input[type="password"]')!, "a-long-password");
    await user.click(screen.getByLabelText(/I accept/));
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("button", { name: "Verify email" })).toBeTruthy();
    expect(calls.find((c) => c.path === "public/hotels/demo/register/")!.body.accept_terms).toBe(true);
  });
});

describe("account security", () => {
  const visit = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    );

  it("asks for the authenticator code only when the account needs one", async () => {
    const calls = fakeApi({
      ...shell,
      "POST auth/login/": (c: { body: any }) =>
        c.body.otp ? { access: "a" } : new Response(JSON.stringify({ error: { code: "mfa_required", detail: "Enter the code." } }), { status: 401 }),
      "GET auth/me/": me([]),
      "GET dashboard/": { cards: [] },
    });
    visit("/login");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/email/i), "s@x.test");
    await user.type(screen.getByLabelText(/password/i), "secret-value");
    expect(screen.queryByLabelText(/authenticator code/i)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await user.type(await screen.findByLabelText(/authenticator code/i), "123456");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findAllByText("Sam Staff");
    expect(calls.filter((c) => c.path === "auth/login/").at(-1)!.body.otp).toBe("123456");
  });

  it("asks for a reset link for the chosen hotel", async () => {
    const calls = fakeApi({ "POST auth/password-reset/": { detail: "If that account exists, a reset link has been emailed." } });
    visit("/forgot-password?hotel=demo");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/email/i), "s@x.test");
    await user.click(screen.getByRole("button", { name: "Email me a link" }));
    await screen.findByText(/a reset link has been emailed/);
    expect(calls.find((c) => c.path === "auth/password-reset/")!.body).toEqual({ tenant: "demo", email: "s@x.test" });
  });

  it("does not send a new password typed two different ways", async () => {
    const calls = fakeApi({ "POST auth/password-reset/confirm/": { detail: "Password changed." } });
    visit("/reset-password?token=abc");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/new password/i), "first-long-password");
    await user.type(screen.getByLabelText(/type it again/i), "other-long-password");
    await user.click(screen.getByRole("button", { name: "Save new password" }));
    await screen.findByText(/not the same/);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows recovery codes once two-step sign-in is turned on", async () => {
    tokens.set({ access: "a" });
    fakeApi({
      "GET auth/me/": me([], { mfa_enabled: false }),
      "POST auth/mfa/setup/": { secret: "ABCDEF", qr_svg: "<svg/>", uri: "otpauth://x" },
      "POST auth/mfa/enable/": { recovery_codes: ["aaaa-1111", "bbbb-2222"] },
    });
    visit("/account");
    const user = userEvent.setup();
    await user.type((await screen.findByRole("button", { name: "Set up" })).closest("form")!.querySelector("input")!, "my-password");
    await user.click(screen.getByRole("button", { name: "Set up" }));
    await user.type(await screen.findByLabelText(/^code/i), "123456");
    await user.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByText("aaaa-1111")).toBeTruthy();
  });
});

describe("sign-in rules", () => {
  it("restores a session after a reload from the cookie, without any stored token", async () => {
    tokens.set(null);
    localStorage.setItem("hh.signed-in", "1");
    const calls = fakeApi({ ...shell, "POST auth/refresh/": { access: "a" }, "GET auth/me/": me([]), "GET dashboard/": { cards: [] } });
    render(
      <MemoryRouter initialEntries={["/app"]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
    expect(calls[0].path).toBe("auth/refresh/");
  });

  it("holds a person whose role requires two-step on their account page until it is on", async () => {
    fakeApi({ ...shell, "GET auth/me/": me([], { two_step_required: true, mfa_enabled: false }) });
    open("/app");
    expect(await screen.findByText(/Your role requires two-step sign-in/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Set up" })).toBeTruthy();
  });
});

describe("notification choices", () => {
  it("offers only what is available and saves the ticks", async () => {
    const state = {
      categories: [{ key: "bookings", label: "Bookings and reviews" }],
      channels: [
        { key: "email", available: true, reason: "" },
        { key: "sms", available: false, reason: "This hotel has not turned it on." },
        { key: "whatsapp", available: false, reason: "This hotel has not turned it on." },
      ],
      preferences: { bookings: [] }, phone: "", phone_confirmed: false,
    };
    const calls = fakeApi({
      ...shell,
      "GET auth/me/": me([]),
      "GET notifications/preferences/": state,
      "PUT notifications/preferences/": state,
    });
    open("/account");
    await userEvent.click(await screen.findByLabelText("Bookings and reviews by Email"));
    expect(screen.getByLabelText<HTMLInputElement>("Bookings and reviews by SMS").disabled).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Save choices" }));
    await screen.findByText("Saved.");
    expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ preferences: { bookings: ["email"] } });
  });
});

describe("public websites", () => {
  const signedOut = { "GET auth/me/": () => respond(401, {}) };
  const at = (path: string) => render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );

  it("opens sign-in only after five clicks on the empty part of the platform bar", async () => {
    fakeApi({ ...signedOut, "GET public/platform/": { name: "NTS Hospitality Hub", contact_email: "", contact_phone: "", whatsapp: "", pricing: "" }, "GET auth/google/config/": { client_id: "" } });
    at("/");
    expect(await screen.findByText("Contact details have not been published yet.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /sign in|log in/i })).toBeNull();
    const door = screen.getByTestId("hidden-door");
    const assigned = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign: assigned, pathname: "/" });
    const asked = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ code: "a8Kp92LmQx7Nw4BcT5Yz1Rj6Hd3Fs9Vb" }), { status: 200 }));
    for (let i = 0; i < 4; i++) await userEvent.click(door);
    expect(asked).not.toHaveBeenCalled(); // four are not enough
    await userEvent.click(screen.getByText("Contact details have not been published yet.")); // another part of the page breaks the run
    for (let i = 0; i < 4; i++) await userEvent.click(door);
    expect(asked).not.toHaveBeenCalled();
    await userEvent.click(door); // the fifth in a row
    await vi.waitFor(() => expect(assigned).toHaveBeenCalledWith("/a8Kp92LmQx7Nw4BcT5Yz1Rj6Hd3Fs9Vb/platform-login"));
    expect(asked).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
    asked.mockRestore();
  });

  it("says plainly when a hotel has not written a policy", async () => {
    fakeApi({
      ...signedOut,
      "GET public/hotels/demo/": { name: "Demo Hotel", slug: "demo", currency: "SLE", city: "Freetown" },
      "GET public/hotels/demo/website/": { privacy_policy: "", terms: "Be kind.", cancellation: { free_days: "2", fee_percent: "50", no_show_fee_percent: "100" }, photos: [], services: [] },
    });
    at("/hotels/demo/policies/privacy");
    expect(await screen.findByText(/has not published this yet/)).toBeTruthy();
    expect(document.title).toBe("Privacy Policy · Demo Hotel");
    expect(document.querySelector('meta[name="robots"]')!.getAttribute("content")).toBe("index, follow");
    await userEvent.click(screen.getByRole("link", { name: "Cancellation and Refund Policy" }));
    expect(await screen.findByText(/at least 2 day\(s\) before arrival/)).toBeTruthy();
  });
});

describe("roles and sign-in", () => {
  const roles = [{ code: "receptionist", name: "Receptionist" }, { code: "housekeeping_staff", name: "Housekeeping Staff" }];

  it("shows only what the active role may do, and switches", async () => {
    const calls = fakeApi({
      ...shell,
      "GET auth/me/": me(["rooms.view"], { role: "receptionist", roles }),
      "GET dashboard/": { cards: [] },
      "POST auth/switch-role/": me([], { role: "housekeeping_staff", roles }),
    });
    open("/app");
    const user = userEvent.setup();
    expect(await screen.findByRole("link", { name: "Rooms" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    await user.click(screen.getByRole("button", { name: "Housekeeping Staff" }));
    await waitFor(() => expect(screen.queryByRole("link", { name: "Rooms" })).toBeNull());
    expect(calls.find((c) => c.path === "auth/switch-role/")!.body).toEqual({ role: "housekeeping_staff" });
  });

  it("does not open a screen the active role does not have", async () => {
    const calls = fakeApi({ ...shell, "GET auth/me/": me(["rooms.view"]) });
    open("/app/reservations");
    expect(await screen.findByText("This screen is not part of your current role.")).toBeTruthy();
    expect(calls.some((c) => c.path.startsWith("reservations/"))).toBe(false);
  });

  it("asks which hotel only when the account is at several, and can show the password", async () => {
    const hotels = [{ slug: "palm", name: "Palm Hotel" }, { slug: "reef", name: "Reef Hotel" }];
    const calls = fakeApi({
      ...shell,
      "POST auth/login/": () => respond(409, { error: { code: "choose_hotel", detail: "Choose.", hotels } }),
      "GET auth/google/config/": { client_id: "" },
    });
    render(
      <MemoryRouter initialEntries={["/login"]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    expect(screen.queryByLabelText(/hotel code/i)).toBeNull();
    await user.type(await screen.findByPlaceholderText("Enter your email"), "s@x.test");
    const password = screen.getByPlaceholderText<HTMLInputElement>("Enter your password");
    await user.type(password, "secret-value");
    expect(password.type).toBe("password");
    await user.click(screen.getByRole("button", { name: "Show characters" }));
    expect(password.type).toBe("text");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await user.click(await screen.findByRole("button", { name: "Reef Hotel" }));
    expect(calls.filter((c) => c.path === "auth/login/").at(-1)!.body).toMatchObject({ tenant: "reef" });
  });
});

describe("profile, guest space and appearance", () => {
  const staff = me([], { role: "receptionist", role_name: "Receptionist", avatar: "/media/avatars/a.jpg" });
  const guest = me([], { role: null, full_name: "Gina Guest", email: "g@x.test" });
  const guestRoutes = {
    ...shell,
    "GET auth/me/": guest,
    "GET public/hotels/demo/": { name: "Demo Hotel", currency: "SLE" },
    "GET my/bookings/": [{ ...booking, status: "confirmed" }],
    "GET my/receipts/": [],
    "GET my/complaints/": [],
  };

  it("shows the picture, name, email and role in the profile menu and the sidebar", async () => {
    fakeApi({ ...shell, "GET auth/me/": staff, "GET dashboard/": { cards: [] } });
    open("/app");
    await userEvent.click(await screen.findByRole("button", { name: "Account menu" }));
    expect(screen.getAllByText("s@x.test").length).toBe(2); // sidebar and open menu
    expect(screen.getAllByText("Receptionist").length).toBeGreaterThan(2);
    expect(document.querySelectorAll('img[src="/media/avatars/a.jpg"]').length).toBe(3);
    expect(screen.getByRole("link", { name: "Your account" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Switch role" })).toBeNull(); // only one role
  });

  it("says it is signing out until the server has answered", async () => {
    let finish!: (r: Response) => void;
    fakeApi({ ...shell, "GET auth/me/": staff, "GET dashboard/": { cards: [] }, "POST auth/logout/": () => new Promise<Response>((r) => (finish = r)) });
    open("/app");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Account menu" }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("alertdialog", { name: "Signing you out" })).toBeTruthy();
    finish(respond(200, {}));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull();
  });

  const hotelSite = {
    "GET public/hotels/demo/": { name: "Demo Hotel", currency: "SLE" },
    "GET public/hotels/demo/offers/": [], "GET public/hotels/demo/packages/": [], "GET public/hotels/demo/venues/": [],
    "GET public/hotels/demo/reviews/": { summary: {}, reviews: [] }, "GET public/hotels/demo/rooms/": [],
    "POST auth/logout/": {}, "POST auth/logout-all/": {},
  };
  const signOut = async () => {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Account menu" }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
  };

  it.each(["/app", "/account"])("lands a hotel user on their hotel's website after signing out from %s", async (from) => {
    fakeApi({ ...shell, ...hotelSite, "GET auth/me/": staff, "GET dashboard/": { cards: [] }, "GET notifications/preferences/": { preferences: {}, categories: [], channels: [] } });
    open(from);
    await signOut();
    expect(await screen.findByRole("heading", { level: 1, name: "Demo Hotel" })).toBeTruthy();
  });

  it("does the same when signing out everywhere", async () => {
    fakeApi({ ...shell, ...hotelSite, "GET auth/me/": staff, "GET notifications/preferences/": { preferences: {}, categories: [], channels: [] } });
    open("/account");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out everywhere" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Demo Hotel" })).toBeTruthy();
  });

  it("lands a platform administrator on the platform website", async () => {
    fakeApi({ ...shell, "GET auth/me/": me([], { tenant: null, role: null, is_platform_admin: true }), "GET dashboard/": { cards: [] }, "POST auth/logout/": {} });
    open("/app");
    await signOut();
    expect(await screen.findByRole("heading", { name: "Run any place guests stay from one system" })).toBeTruthy();
  });

  it.each([
    ["/login?hotel=demo", "Visit the Demo Hotel website", "/hotels/demo"],
    ["/reset-password?token=t&hotel=demo", "Visit the Demo Hotel website", "/hotels/demo"],
    ["/login", "Visit the NTS Hospitality Hub website", "/"],
    ["/login?hotel=platform", "Visit the NTS Hospitality Hub website", "/"],
  ])("links the form at %s to the right website", async (path, name, href) => {
    fakeApi({ "GET public/hotels/demo/": { name: "Demo Hotel" }, "GET auth/google/config/": { client_id: "" } });
    render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    expect((await screen.findByRole("link", { name })).getAttribute("href")).toBe(href);
  });

  it("uploads and removes a profile picture", async () => {
    const calls = fakeApi({
      ...shell,
      "GET auth/me/": me([], { role: "receptionist" }),
      "GET notifications/preferences/": { preferences: {}, categories: [], channels: [] },
      "POST auth/me/avatar/": me([], { role: "receptionist", avatar: "/media/avatars/new.jpg" }),
      "DELETE auth/me/avatar/": me([], { role: "receptionist", avatar: null }),
    });
    open("/account");
    const user = userEvent.setup();
    await user.upload(await screen.findByLabelText("Choose a profile picture"), new File(["x"], "me.png", { type: "image/png" }));
    expect(await screen.findByText("Picture saved.")).toBeTruthy();
    expect(document.querySelector('img[src="/media/avatars/new.jpg"]')).toBeTruthy();
    expect(calls.find((c) => c.path === "auth/me/avatar/")!.body.get("avatar").name).toBe("me.png");
    await user.click(screen.getByRole("button", { name: "Remove" }));
    await user.click(await screen.findByRole("button", { name: "Remove picture" }));
    expect(await screen.findByText("Picture removed.")).toBeTruthy();
    expect(document.querySelector('img[src="/media/avatars/new.jpg"]')).toBeNull();
  });

  it("gives a guest their own space and nothing of the staff's", async () => {
    const calls = fakeApi(guestRoutes);
    open("/app");
    expect(await screen.findByText("Welcome back, Gina")).toBeTruthy();
    for (const name of ["My bookings", "Receipts", "Profile and settings"]) expect(screen.getAllByRole("link", { name: new RegExp(name) }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: "Rooms" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Reservations" })).toBeNull();
    expect(await screen.findByText("BK-ABC")).toBeTruthy();
    expect(calls.some((c) => c.path.startsWith("dashboard") || c.path.startsWith("reservations"))).toBe(false);
  });

  it("keeps a guest off staff screens and sends the emailed booking link to their space", async () => {
    const calls = fakeApi(guestRoutes);
    open("/app/reservations");
    expect(await screen.findByText("This screen is not part of your current role.")).toBeTruthy();
    expect(calls.some((c) => c.path.startsWith("reservations"))).toBe(false);
    cleanup();
    open("/hotels/demo/my-bookings");
    expect(await screen.findByRole("heading", { name: "My bookings" })).toBeTruthy();
    expect(await screen.findByText("BK-ABC")).toBeTruthy();
  });

  it("switches between light and dark and remembers it", async () => {
    fakeApi({ ...shell, "GET auth/me/": staff, "GET dashboard/": { cards: [] } });
    open("/app");
    await userEvent.click(await screen.findByRole("button", { name: "Switch to dark mode" }));
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(localStorage.getItem("hh.theme")).toBe("dark");
    await userEvent.click(screen.getByRole("button", { name: "Switch to light mode" }));
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });
});

describe("website messages and feedback", () => {
  const hotel = {
    "GET public/hotels/demo/": { name: "Demo Hotel", currency: "SLE", whatsapp_number: "+232 76 123456" },
    "GET public/hotels/demo/website/": { privacy_policy: "", terms: "", directions: "", cancellation: { free_days: "2", fee_percent: "50", no_show_fee_percent: "100" }, photos: [], services: [] },
    "POST public/hotels/demo/contact/": { detail: "Thank you. Your message has been received." },
    "POST public/hotels/demo/feedback/": { detail: "Thank you. Your message has been received." },
  };
  const visit = (path: string) =>
    render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);

  it("sends a contact message only with agreement, and offers WhatsApp", async () => {
    const calls = fakeApi(hotel);
    visit("/hotels/demo/contact");
    const user = userEvent.setup();
    await user.type(await screen.findByPlaceholderText("Enter your full name"), "Ann Visitor");
    await user.type(screen.getByPlaceholderText("Enter your email"), "ann@x.test");
    await user.type(screen.getByPlaceholderText("Enter your message"), "Do you have rooms in May?");
    await user.click(screen.getByLabelText(/I agree that Demo Hotel may use these details/));
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText(/Your message has been received/)).toBeTruthy();
    expect(calls.find((c) => c.path === "public/hotels/demo/contact/")!.body).toMatchObject({ name: "Ann Visitor", consent: true });
    expect(screen.getAllByRole("link", { name: /Chat on WhatsApp/ })[0].getAttribute("href")).toMatch(/^https:\/\/wa\.me\/23276123456/);
  });

  it("takes feedback from the hotel website", async () => {
    const calls = fakeApi(hotel);
    visit("/hotels/demo/contact");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Give feedback" }));
    await user.selectOptions(screen.getByLabelText(/your rating/i), "4");
    await user.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findAllByText(/Your message has been received/)).toBeTruthy();
    expect(calls.find((c) => c.path === "public/hotels/demo/feedback/")!.body).toMatchObject({ rating: 4, category: "other" });
  });

  it("lets a hotel admin read and mark feedback", async () => {
    const calls = fakeApi({
      ...shell,
      "GET auth/me/": me(["settings.manage"]),
      "GET feedback/": { count: 1, results: [{ id: "f1", rating: 5, category: "rooms", name: "Ben", message: "Lovely stay", status: "new", created_at: "2026-12-06T10:00:00Z" }] },
      "POST feedback/f1/read/": { id: "f1", status: "read" },
    });
    open("/app/feedback");
    expect(await screen.findByText("Lovely stay")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Mark as read" }));
    await waitFor(() => expect(calls.some((c) => c.path === "feedback/f1/read/")).toBe(true));
  });
});
