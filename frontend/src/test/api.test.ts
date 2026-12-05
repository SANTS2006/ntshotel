import { afterEach, describe, expect, it, vi } from "vitest";
import { api, encode, setOnExpired, tokens } from "../lib/api";
import { clean, type Field } from "../components/ui";
import { fakeApi, respond } from "./server";

afterEach(() => tokens.set(null));

describe("session handling", () => {
  it("refreshes once for requests that expire together, then retries them", async () => {
    tokens.set({ access: "old" });
    const calls = fakeApi({
      "GET a/": (c: { auth: string }) => (c.auth === "Bearer new" ? { ok: "a" } : respond(401, {})),
      "GET b/": (c: { auth: string }) => (c.auth === "Bearer new" ? { ok: "b" } : respond(401, {})),
      "POST auth/refresh/": { access: "new" },
    });
    expect(await Promise.all([api("a/"), api("b/")])).toEqual([{ ok: "a" }, { ok: "b" }]);
    expect(calls.filter((c) => c.path === "auth/refresh/")).toHaveLength(1);
    expect(tokens.get()).toEqual({ access: "new" });
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("new");
  });

  it("signs out when the refresh token is rejected", async () => {
    tokens.set({ access: "old" });
    const expired = vi.fn();
    setOnExpired(expired);
    fakeApi({ "GET a/": () => respond(401, { detail: "expired" }), "POST auth/refresh/": () => respond(401, {}) });
    await expect(api("a/")).rejects.toThrow("expired");
    expect(tokens.get()).toBeNull();
    expect(expired).toHaveBeenCalled();
  });

  it("turns field errors into readable text", async () => {
    fakeApi({ "POST x/": () => respond(400, { error: { code: "invalid", detail: { check_out: ["Too early."] } } }) });
    await expect(api("x/", { method: "POST", body: {} })).rejects.toThrow("check out: Too early.");
  });
});

describe("request bodies", () => {
  it("sends JSON, or a multipart form when there is a file", () => {
    expect(encode({ name: "x", on: false })).toBe('{"name":"x","on":false}');
    const form = encode({ image: new File(["1"], "a.png"), caption: "Front", empty: undefined }) as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect([...form.keys()]).toEqual(["image", "caption"]);
  });

  it("drops untouched blanks but keeps a text box the user emptied", () => {
    const fields: Field[] = [{ name: "phone" }, { name: "note" }, { name: "price", type: "money" }, { name: "logo", type: "file" }];
    expect(clean({ phone: "", note: "", price: "", logo: "/media/old.png" }, fields, { phone: "123", price: "5" }))
      .toEqual({ phone: "" });
  });
});

describe("a busy server", () => {
  it("does not sign the person out when refreshing is rate limited", async () => {
    tokens.set({ access: "old" });
    const expired = vi.fn();
    setOnExpired(expired);
    fakeApi({ "GET a/": () => respond(401, {}), "POST auth/refresh/": () => respond(429, {}) });
    await expect(api("a/")).rejects.toThrow("busy");
    expect(tokens.get()).toEqual({ access: "old" });
    expect(tokens.remembered()).toBe(true);
    expect(expired).not.toHaveBeenCalled();
  });
});
