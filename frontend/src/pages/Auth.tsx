import { motion } from "framer-motion";
import { Globe } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { BrandLogo, useHotelBrand } from "../components/Brand";
import { ThemeToggle } from "../components/ThemeToggle";
import { ApiError, post } from "../lib/api";
import type { Row } from "../lib/api";
import { useAuth, websiteOf } from "../lib/auth";
import { Button, ErrorNote, Form, Notice, buttonClass, useData } from "../components/ui";
import { GoogleButton } from "../components/GoogleButton";

const signIn = (hotel: string) => (hotel ? `/login?hotel=${encodeURIComponent(hotel)}` : "/login");

/** The name of the hotel whose sign-in link was followed, so the page can say where you are signing in. */
function useHotelName(slug: string) {
  return useData<{ name?: string }>(slug && slug !== "platform" ? `public/hotels/${encodeURIComponent(slug)}/` : null).data?.name;
}

/** `hotel` is the web code of the hotel this form belongs to; empty or "platform" means NTSHOTEL itself. */
function Shell({ title, where, hotel, children }: { title: string; where?: string; hotel?: string | null; children: ReactNode }) {
  const own = hotel && hotel !== "platform" ? hotel : "";
  const info = useHotelBrand(own || null);
  const platform = useData<Row>(own ? null : "public/platform/").data;
  const name = own ? info?.name : undefined;
  const website = websiteOf({ tenant: own || null });
  const lines = own
    ? [[info?.address, info?.city].filter(Boolean).join(", "), info?.contact_phone, info?.contact_email]
    : [platform?.contact_email, platform?.contact_phone];
  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <aside className="relative overflow-hidden bg-navy p-12 text-white max-lg:hidden lg:flex lg:flex-col lg:justify-between">
        <div aria-hidden="true" className="pointer-events-none absolute -bottom-40 -right-40 size-[34rem] rounded-full border border-gold/25" />
        <div aria-hidden="true" className="pointer-events-none absolute -bottom-24 -right-24 size-[22rem] rounded-full border border-gold/20" />
        <Link to={website} className="relative flex items-center gap-3">
          <span className="flex size-11 items-center justify-center rounded-xl logo-chip p-1"><BrandLogo className="size-9" /></span>
          <span className="text-sm font-semibold uppercase tracking-[0.22em]">{own ? (name ?? "") : (platform?.name ?? "NTSHOTEL")}</span>
        </Link>
        <div className="relative">
          <h2 className="display max-w-md text-4xl leading-tight">{own ? `Welcome to ${name ?? "our hotel"}` : "Run your hotel or hostel from one system"}</h2>
          <p className="mt-6 max-w-sm text-sm leading-relaxed text-slate-300">
            {own ? (info?.description || "Sign in to manage your stay, or to work with our team.") : "Reservations, front desk, payments, housekeeping and staff in one place."}
          </p>
        </div>
        <ul className="relative space-y-1 text-xs text-slate-400">
          {lines.filter(Boolean).map((l) => <li key={String(l)}>{l}</li>)}
        </ul>
      </aside>
      <main className="relative flex items-center justify-center px-4 py-10">
        <ThemeToggle className="absolute right-4 top-4" />
        <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} className="w-full max-w-sm">
          <BrandLogo className="mb-6 size-14 lg:hidden" />
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          {where && <p className="mt-1 text-sm text-slate-500">to <span className="font-medium text-ink">{where}</span></p>}
          <div className="mb-6" />
          <div className="card !p-6 [&_button[type=submit]]:w-full">{children}</div>
          <Link to={website} className={`${buttonClass("secondary")} mt-4 w-full !whitespace-normal py-2 text-center`}>
            <Globe className="size-4 shrink-0" aria-hidden="true" />
            {own ? `Visit the ${name ?? "hotel"} website` : `Visit the ${platform?.name ?? "NTSHOTEL"} website`}
          </Link>
        </motion.div>
      </main>
    </div>
  );
}

export function Login() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [needsCode, setNeedsCode] = useState(false);
  // the hotel comes from the link that was followed; without one the server finds it from the account
  const hotel = params.get("hotel") ?? "";
  const hotelName = useHotelName(hotel);
  const [choice, setChoice] = useState<{ email: string; password: string; hotels: { slug: string; name: string }[] } | null>(null);
  const [error, setError] = useState("");
  const next = params.get("next") ?? "";
  // only ever an address inside this site
  const done = () => navigate(next.startsWith("/") && !next.startsWith("//") ? next : "/app");
  const choose = (slug: string) => {
    setError("");
    login(choice!.email, choice!.password, slug).then(done).catch((e) => {
      // a two-step account asks for its code on the form, now aimed at the chosen hotel
      if (e instanceof ApiError && e.code === "mfa_required") navigate(`/login?hotel=${encodeURIComponent(slug)}`);
      else setError(e.message);
      setChoice(null);
    });
  };
  return (
    <Shell title="Sign in" where={hotelName} hotel={hotel}>
      {choice ? (
        <div className="space-y-2">
          <p className="mb-3 text-sm text-slate-600">This email has an account in more than one place. Which one do you want?</p>
          {choice.hotels.map((h) => <Button key={h.slug} variant="secondary" className="w-full" onClick={() => choose(h.slug)}>{h.name}</Button>)}
          <Button variant="ghost" className="w-full" onClick={() => setChoice(null)}>Back</Button>
        </div>
      ) : (
      <Form key={hotel} submit="Sign in" fields={[
        { name: "email", type: "email", required: true },
        { name: "password", type: "password", required: true },
        ...(needsCode ? [{ name: "otp", label: "Authenticator code", required: true, help: "Six digits from your app, or one of your recovery codes." }] : []),
      ]} onSubmit={async (v) => {
        try {
          await login(v.email, v.password, hotel, v.otp);
        } catch (e) {
          if (e instanceof ApiError && e.code === "choose_hotel") {
            setChoice({ email: v.email, password: v.password, hotels: e.data.hotels });
            return;
          }
          if (!(e instanceof ApiError && e.code === "mfa_required")) throw e;
          setNeedsCode(true);
          return;
        }
        done();
      }} />
      )}
      <ErrorNote message={error} />
      <p className="mt-4 text-sm">
        <Link className="link" to={hotel ? `/forgot-password?hotel=${encodeURIComponent(hotel)}` : "/forgot-password"}>Forgot your password?</Link>
      </p>
      <GoogleButton tenant={hotel || "platform"} onDone={done} />
    </Shell>
  );
}

export function Activate() {
  const [params] = useSearchParams();
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const token = params.get("token");
  const hotel = params.get("hotel") ?? "";
  const activate = () => post("auth/activate/", { token }, false).then((d) => setMessage(d.detail)).catch((e) => setError(e.message));
  return (
    <Shell title="Activate account" hotel={hotel}>
      <div className="space-y-3 text-sm">
        {message ? <Notice>{message}</Notice> : <Button onClick={activate} disabled={!token}>Activate my account</Button>}
        <ErrorNote message={error || (!token ? "This link is incomplete." : "")} />
        <p><Link className="link" to={signIn(hotel)}>Go to sign in</Link></p>
      </div>
    </Shell>
  );
}

export function ForgotPassword() {
  const [params] = useSearchParams();
  const [message, setMessage] = useState("");
  const hotel = params.get("hotel") ?? "";
  const hotelName = useHotelName(hotel);
  return (
    <Shell title="Reset your password" hotel={hotel}>
      {message ? <Notice>{message}</Notice> : (
        <Form submit="Email me a link" fields={[
          { name: "email", type: "email", required: true, help: hotelName ? `For your account at ${hotelName}.` : undefined },
        ]} onSubmit={async (v) => setMessage((await post("auth/password-reset/", { tenant: hotel, email: v.email }, false)).detail)} />
      )}
      <p className="mt-4 text-sm"><Link className="link" to={signIn(hotel)}>Back to sign in</Link></p>
    </Shell>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const { forget } = useAuth();
  const [message, setMessage] = useState("");
  const token = params.get("token");
  const hotel = params.get("hotel") ?? "";
  return (
    <Shell title="Choose a new password" hotel={hotel}>
      {!token && <ErrorNote message="This link is incomplete." />}
      {message && <Notice>{message}</Notice>}
      {token && !message && (
        <Form submit="Save new password" fields={[
          { name: "new_password", type: "password", required: true, help: "At least 10 characters." },
          { name: "again", label: "Type it again", type: "password", required: true, placeholder: "Enter your new password again" },
        ]} onSubmit={async (v) => {
          if (v.new_password !== v.again) throw new Error("The two passwords are not the same.");
          const done = await post("auth/password-reset/confirm/", { token, new_password: v.new_password }, false);
          forget();
          setMessage(done.detail);
        }} />
      )}
      <p className="mt-4 text-sm"><Link className="link" to={signIn(hotel)}>Go to sign in</Link></p>
    </Shell>
  );
}

export function ChangePassword() {
  const { me, logout, forget } = useAuth();
  return (
    <Shell title="Choose a new password" hotel={me?.is_platform_admin ? "" : me?.tenant}>
      <p className="mb-3 text-sm text-slate-600">Your temporary password must be replaced. You will sign in again afterwards.</p>
      <Form submit="Change password" fields={[
        { name: "old_password", label: "Current password", type: "password", required: true },
        { name: "new_password", type: "password", required: true },
      ]} onSubmit={async (v) => {
        await post("auth/change-password/", v);
        forget();
      }} />
      <Button variant="secondary" className="mt-2" onClick={logout}>Sign out</Button>
    </Shell>
  );
}
