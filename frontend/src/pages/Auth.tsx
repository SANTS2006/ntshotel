import { motion } from "framer-motion";
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { BrandLogo } from "../components/Brand";
import { ApiError, post } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Form, Notice } from "../components/ui";
import { GoogleButton } from "../components/GoogleButton";

function Shell({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} className="card w-full max-w-sm p-6">
        <h1 className="mb-4 flex items-center gap-2 text-xl font-semibold"><BrandLogo className="size-10" /> {title}</h1>
        {children}
      </motion.div>
    </div>
  );
}

export function Login() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [needsCode, setNeedsCode] = useState(false);
  const hotel = params.get("hotel");
  return (
    <Shell title="Sign in">
      <Form submit="Sign in" initial={{ tenant: params.get("hotel") ?? "" }} fields={[
        { name: "tenant", label: "Hotel code", help: "The short name in your hotel's web address. Leave empty for platform administrators." },
        { name: "email", type: "email", required: true },
        { name: "password", type: "password", required: true },
        ...(needsCode ? [{ name: "otp", label: "Authenticator code", required: true, help: "Six digits from your app, or one of your recovery codes." }] : []),
      ]} onSubmit={async (v) => {
        try {
          await login(v.email, v.password, v.tenant ?? "", v.otp);
        } catch (e) {
          if (!(e instanceof ApiError && e.code === "mfa_required")) throw e;
          setNeedsCode(true);
          return;
        }
        navigate(params.get("next") ?? "/app");
      }} />
      <p className="mt-3 text-sm">
        <Link className="text-brand underline" to={hotel ? `/forgot-password?hotel=${encodeURIComponent(hotel)}` : "/forgot-password"}>Forgot your password?</Link>
      </p>
      {params.get("hotel") && <GoogleButton tenant={params.get("hotel")!} onDone={() => navigate(params.get("next") ?? "/app")} />}
    </Shell>
  );
}

export function Activate() {
  const [params] = useSearchParams();
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const token = params.get("token");
  const activate = () => post("auth/activate/", { token }, false).then((d) => setMessage(d.detail)).catch((e) => setError(e.message));
  return (
    <Shell title="Activate account">
      <div className="space-y-3 text-sm">
        {message ? <Notice>{message}</Notice> : <Button onClick={activate} disabled={!token}>Activate my account</Button>}
        <ErrorNote message={error || (!token ? "This link is incomplete." : "")} />
        <p><Link className="text-brand underline" to="/login">Go to sign in</Link></p>
      </div>
    </Shell>
  );
}

export function ForgotPassword() {
  const [params] = useSearchParams();
  const [message, setMessage] = useState("");
  const hotel = params.get("hotel") ?? "";
  return (
    <Shell title="Reset your password">
      {message ? <Notice>{message}</Notice> : (
        <Form submit="Email me a link" initial={{ tenant: hotel }} fields={[
          { name: "tenant", label: "Hotel code", help: "Leave empty for platform administrators." },
          { name: "email", type: "email", required: true },
        ]} onSubmit={async (v) => setMessage((await post("auth/password-reset/", v, false)).detail)} />
      )}
      <p className="mt-3 text-sm"><Link className="text-brand underline" to={hotel ? `/login?hotel=${encodeURIComponent(hotel)}` : "/login"}>Back to sign in</Link></p>
    </Shell>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const { forget } = useAuth();
  const [message, setMessage] = useState("");
  const token = params.get("token");
  return (
    <Shell title="Choose a new password">
      {!token && <ErrorNote message="This link is incomplete." />}
      {message && <Notice>{message}</Notice>}
      {token && !message && (
        <Form submit="Save new password" fields={[
          { name: "new_password", type: "password", required: true, help: "At least 10 characters." },
          { name: "again", label: "Type it again", type: "password", required: true },
        ]} onSubmit={async (v) => {
          if (v.new_password !== v.again) throw new Error("The two passwords are not the same.");
          const done = await post("auth/password-reset/confirm/", { token, new_password: v.new_password }, false);
          forget();
          setMessage(done.detail);
        }} />
      )}
      <p className="mt-3 text-sm"><Link className="text-brand underline" to="/login">Go to sign in</Link></p>
    </Shell>
  );
}

export function ChangePassword() {
  const { logout, forget } = useAuth();
  return (
    <Shell title="Choose a new password">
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
