import { motion } from "framer-motion";
import { ArrowUpRight, Globe, ShieldCheck } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { BrandLogo, useHotelBrand } from "../components/Brand";
import { ThemeToggle } from "../components/ThemeToggle";
import { ApiError, post } from "../lib/api";
import type { Row } from "../lib/api";
import { useAuth, websiteOf } from "../lib/auth";
import { Button, ErrorNote, Form, Notice, buttonClass, useData } from "../components/ui";
import { GoogleButton } from "../components/GoogleButton";
import { Unavailable } from "./Unavailable";

const signIn = (hotel: string) => (hotel ? `/login?hotel=${encodeURIComponent(hotel)}` : "/login");

/** The name of the hotel whose sign-in link was followed, so the page can say where you are signing in. */
function useHotelName(slug: string) {
  return useData<{ name?: string }>(slug && slug !== "platform" ? `public/hotels/${encodeURIComponent(slug)}/` : null).data?.name;
}

/** A hotel that is suspended or removed shows its unavailable page instead of its sign-in and password screens. */
function HotelGate({ children }: { children: ReactNode }) {
  const slug = useSearchParams()[0].get("hotel") ?? "";
  const { data } = useData<{ unavailable?: "suspended" | "deleted"; name?: string; contact_email?: string; contact_phone?: string }>(slug && slug !== "platform" ? `public/hotels/${encodeURIComponent(slug)}/` : null);
  if (data?.unavailable) return <Unavailable kind={data.unavailable} name={data.name} email={data.contact_email} phone={data.contact_phone} />;
  return <>{children}</>;
}

export const Login = () => <HotelGate><LoginForm /></HotelGate>;
export const ForgotPassword = () => <HotelGate><ForgotPasswordForm /></HotelGate>;
export const ResetPassword = () => <HotelGate><ResetPasswordForm /></HotelGate>;

/** `hotel` is the web code of the hotel this form belongs to; empty or "platform" means NTS Hospitality Hub itself. */
type Swap = { text: string; label: string; to: string };

/** The page every sign-in screen sits in: a form beside a panel in the hotel's own colours that says whose door this is.
 *  Sign in and register share it, and the panel slides across when you move between them. */
function Shell({ title, where, hotel, children, flip, swap }: { title: string; where?: string; hotel?: string | null; children: ReactNode; flip?: boolean; swap?: Swap }) {
  const own = hotel && hotel !== "platform" ? hotel : "";
  const info = useHotelBrand(own || null);
  const platform = useData<Row>(own ? null : "public/platform/").data;
  const name = own ? info?.name : platform?.name ?? "NTS Hospitality Hub";
  const website = websiteOf({ tenant: own || null });
  const lines = own
    ? [[info?.address, info?.city].filter(Boolean).join(", "), info?.contact_phone, info?.contact_email]
    : [platform?.contact_email, platform?.contact_phone];
  const action: Swap = swap ?? { text: "Remembered it?", label: "Back to sign in", to: signIn(hotel ?? "") };
  const button = "mt-8 inline-flex min-h-11 max-w-full items-center justify-center rounded-lg border border-white/70 px-6 sm:px-8 text-sm font-semibold uppercase tracking-wider text-white transition hover:bg-white hover:text-ink";
  const slide = { type: "spring", stiffness: 260, damping: 30 } as const;
  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-x-hidden bg-canvas px-3 py-14 sm:px-[5%] sm:py-10">
      <ThemeToggle className="absolute right-4 top-4" />
      <div className="grid w-full max-w-5xl grid-cols-[minmax(0,1fr)] overflow-hidden rounded-3xl bg-surface shadow-float md:min-h-[34rem] md:grid-cols-2">
        <motion.div layout transition={slide} className={`order-2 flex min-w-0 flex-col justify-center px-5 py-8 sm:px-12 sm:py-10 ${flip ? "md:order-2" : "md:order-1"}`}>
          <div className="mx-auto w-full max-w-sm">
            <Link to={website} className="mb-6 flex items-center gap-3 md:hidden"><BrandLogo className="size-10" /><span className="font-semibold">{name}</span></Link>
            <h1 className="display text-3xl">{title}</h1>
            {where && <p className="mt-1 text-sm text-slate-500">to <span className="font-medium text-ink">{where}</span></p>}
            <div className="mt-6 [&_button[type=submit]]:w-full">{children}</div>
            {own && (
              <p className="mt-6 flex items-center gap-2 text-xs text-slate-500">
                <ShieldCheck className="size-4 shrink-0 text-brand" aria-hidden="true" />
                Your details are used only by {name ?? "this hotel"} and are never shown to any other hotel.
              </p>
            )}
            <Link to={website} className="group mt-6 flex min-h-12 w-full items-center justify-center gap-2.5 rounded-xl border border-brand/30 bg-brand/5 px-5 text-sm font-semibold text-brand transition duration-200 hover:-translate-y-0.5 hover:border-brand hover:bg-brand hover:text-white hover:shadow-lg">
              <Globe className="size-4 shrink-0" aria-hidden="true" />
              <span className="min-w-0 text-center leading-snug">Visit the {name ? `${name} ` : ""}website</span>
              <ArrowUpRight className="size-4 shrink-0 transition group-hover:translate-x-0.5 group-hover:-translate-y-0.5" aria-hidden="true" />
            </Link>
          </div>
        </motion.div>
        <motion.aside layout transition={slide} className={`relative order-1 flex min-w-0 flex-col items-center justify-center overflow-hidden bg-linear-to-br from-brand via-brand to-navy px-5 py-7 text-center text-white sm:px-8 md:py-14 ${flip ? "md:order-1" : "md:order-2"}`}>
          <div aria-hidden="true" className="pointer-events-none absolute -bottom-24 -right-24 size-80 rounded-full border border-white/20" />
          <div aria-hidden="true" className="pointer-events-none absolute -left-16 -top-16 size-56 rounded-full border border-white/15" />
          <Link to={website} className="relative flex size-16 items-center justify-center rounded-2xl logo-chip p-1.5 max-md:hidden"><BrandLogo className="size-full" /></Link>
          <h2 className="display relative mt-5 text-2xl max-md:mt-0 sm:text-3xl">{own ? `Welcome to ${name ?? "our hotel"}` : `Welcome to ${name}`}</h2>
          <p className="relative mt-3 max-w-xs text-sm leading-relaxed text-white/85 max-md:hidden">
            {own ? (info?.description || "Book stays, manage your reservations and work with our team.") : "Reservations, front desk, payments, housekeeping and staff in one place."}
          </p>
          <p className="relative mt-4 text-sm font-medium md:mt-6">{action.text}</p>
          {action.to.startsWith("/#")
            ? <a href={action.to} className={`relative ${button} !mt-3`}>{action.label}</a>
            : <Link to={action.to} className={`relative ${button} !mt-3`}>{action.label}</Link>}
          <ul className="relative mt-8 space-y-1 text-xs text-white/70 max-md:hidden">
            {lines.filter(Boolean).map((l) => <li key={String(l)}>{l}</li>)}
          </ul>
        </motion.aside>
      </div>
    </div>
  );
}

/** Create a guest account, then enter the emailed code. Lives on its own page. */
function RegisterForm({ slug, name, onDone }: { slug: string; name?: string; onDone: () => void }) {
  const [email, setEmail] = useState("");
  if (email)
    return (
      <>
        <p className="mb-3 text-sm text-slate-600">If {email} can be registered, a code is on its way. Enter it below.</p>
        <Form submit="Verify email" fields={[{ name: "code", required: true }]}
          onSubmit={(v) => post("auth/verify-email/", { tenant: slug, email, code: v.code }, false).then(onDone)} />
        <Button variant="secondary" className="mt-2 w-full" onClick={() => post("auth/resend-code/", { tenant: slug, email }, false)}>Send a new code</Button>
      </>
    );
  return (
    <>
      <p className="mb-3 text-sm text-slate-600">
        Read the <Link className="link" target="_blank" to={`/hotels/${slug}/policies/terms`}>Terms and Conditions</Link> and{" "}
        <Link className="link" target="_blank" to={`/hotels/${slug}/policies/privacy`}>Privacy Policy</Link>{name ? ` of ${name}` : ""}.
      </p>
      <Form submit="Create account" fields={[
        { name: "full_name", required: true },
        { name: "email", type: "email", required: true },
        { name: "phone" },
        { name: "password", type: "password", required: true },
        { name: "accept_terms", type: "checkbox", label: "I accept the Terms and Conditions and Privacy Policy" },
      ]} onSubmit={(v) => post(`public/hotels/${slug}/register/`, { accept_terms: false, ...v }, false).then(() => setEmail(v.email))} />
      <GoogleButton tenant={slug} onDone={() => (window.location.href = "/app")} />
    </>
  );
}

function LoginForm() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [needsCode, setNeedsCode] = useState(false);
  // the hotel comes from the link that was followed; without one the server finds it from the account
  const hotel = useLocation().pathname === "/platform-login" ? "platform" : params.get("hotel") ?? "";
  const hotelName = useHotelName(hotel);
  const registering = useLocation().pathname === "/register" && !!hotel && hotel !== "platform";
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
    <Shell title={registering ? "Create your account" : "Sign in"} where={hotelName} hotel={hotel} flip={registering}
      swap={registering ? { text: "Already have an account?", label: "Sign in", to: signIn(hotel) }
        : hotel && hotel !== "platform" ? { text: "New here? Create an account to book and manage your stays.", label: "Register", to: `/register?hotel=${encodeURIComponent(hotel)}` }
        : { text: "Want your property on NTS Hospitality Hub?", label: "Talk to us", to: "/#contact" }}>
      {registering ? (
        <RegisterForm slug={hotel} name={hotelName} onDone={() => navigate(`/login?hotel=${encodeURIComponent(hotel)}`, { state: { registered: true } })} />
      ) : choice ? (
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
      {!registering && (
        <>
          <p className="mt-4 text-sm">
            <Link className="link" to={hotel ? `/forgot-password?hotel=${encodeURIComponent(hotel)}` : "/forgot-password"}>Forgot your password?</Link>
          </p>
          <GoogleButton tenant={hotel || "platform"} onDone={done} />
        </>
      )}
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

function ForgotPasswordForm() {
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

function ResetPasswordForm() {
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
