/** What a signed-in person manages for themselves: details, password, two-step sign-in and other sessions. */
import { ArrowLeft } from "lucide-react";
import { useState } from "react";
import { Link, Navigate } from "react-router-dom";
import { api, post } from "../lib/api";
import { useAuth } from "../lib/auth";
import { BrandLogo } from "../components/Brand";
import { Avatar, Button, ErrorNote, Form, Notice, Section, Spinner } from "../components/ui";
import { ChangePassword } from "./Auth";
import { MyData } from "./GuestPrivacy";
import { NotificationChoices } from "./NotificationChoices";

function TwoStep() {
  const { me, reload } = useAuth();
  const [setup, setSetup] = useState<{ secret: string; qr_svg: string } | null>(null);
  const [codes, setCodes] = useState<string[]>([]);

  if (codes.length)
    return (
      <>
        <Notice>Two-step sign-in is on.</Notice>
        <p className="text-sm">Save these recovery codes somewhere safe. Each works once if you lose your phone. They are not shown again.</p>
        <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-1 rounded-lg bg-slate-50 p-3 font-mono text-sm">
          {codes.map((c) => <li key={c}>{c}</li>)}
        </ul>
        <Button onClick={() => setCodes([])}>I have saved them</Button>
      </>
    );

  if (me!.mfa_enabled)
    return (
      <>
        <p className="text-sm">On. Signing in asks for a code from your authenticator app.</p>
        {me!.two_step_required ? <p className="text-sm text-slate-600">Your role requires it, so it cannot be turned off.</p> : <Form key="off" submit="Turn off" fields={[
          { name: "password", type: "password", required: true },
          { name: "code", label: "Authenticator or recovery code", required: true },
        ]} onSubmit={async (v) => {
          await post("auth/mfa/disable/", v);
          await reload();
        }} />}
      </>
    );

  if (setup)
    return (
      <>
        <p className="text-sm">Scan this with an authenticator app, then enter the six digits it shows.</p>
        <img alt="Authenticator QR code" className="size-52" src={`data:image/svg+xml;utf8,${encodeURIComponent(setup.qr_svg)}`} />
        <p className="text-xs text-slate-500">Or type this key: <span className="break-all font-mono">{setup.secret}</span></p>
        <Form key="confirm" submit="Turn on" fields={[{ name: "code", required: true }]} onSubmit={async (v) => {
          const done = await post("auth/mfa/enable/", v);
          setSetup(null);
          setCodes(done.recovery_codes);
          await reload();
        }} />
      </>
    );

  return (
    <>
      <p className="text-sm">Off. Turn it on so a stolen password is not enough to get into your account.</p>
      <Form key="start" submit="Set up" fields={[{ name: "password", type: "password", required: true }]}
        onSubmit={async (v) => setSetup(await post("auth/mfa/setup/", v))} />
    </>
  );
}

export function Account() {
  const { me, loading, forget, reload } = useAuth();
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [signedOut, setSignedOut] = useState("");

  const home = me ? (me.role || me.is_platform_admin ? "/app" : `/hotels/${me.tenant}`) : "";
  const signInPath = signedOut || "/login";
  if (loading) return <Spinner />;
  if (!me) return <Navigate to={signInPath} replace />;
  if (me.must_change_password) return <ChangePassword />;

  const leave = () => {
    setSignedOut(me.tenant ? `/login?hotel=${me.tenant}` : "/login");
    forget();
  };

  return (
    <div className="min-h-screen">
      <header className="border-b border-line bg-white">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between px-4">
          <Link className="link inline-flex items-center gap-2 text-sm" to={home}><ArrowLeft className="size-4" aria-hidden="true" />Back</Link>
          <BrandLogo className="size-9" />
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8">
        <div className="mb-8 flex items-center gap-4">
          <Avatar name={me.full_name || me.email} className="size-14 !bg-ink !text-base !text-white" />
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-tight">Your account</h1>
            <p className="break-all text-sm text-slate-500">{me.email}</p>
          </div>
        </div>
        {me.two_step_required && !me.mfa_enabled && (
          <div className="mb-6"><Notice>Your role requires two-step sign-in. Turn it on below to continue.</Notice></div>
        )}
        <Section title="Your details" description="How your name appears, and where texts reach you.">
          {saved && <Notice>{saved}</Notice>}
          <Form submit="Save details" initial={{ full_name: me.full_name, phone: me.phone ?? "" }} fields={[
            { name: "full_name", required: true },
            { name: "phone", help: "With the country code, like +232 76 123456, if you want texts." },
          ]} onSubmit={async (v) => {
            await api("auth/me/", { method: "PATCH", body: v });
            await reload();
            setSaved("Saved.");
          }} />
        </Section>
        {!me.is_platform_admin && (
          <Section title="Notifications" description="Where else you want a copy.">
            <NotificationChoices phone={me.phone ?? ""} />
          </Section>
        )}
        {me.tenant && !me.role && !me.is_platform_admin && (
          <Section title="Your data" description="What this hotel holds about you.">
            <MyData />
          </Section>
        )}
        <Section title="Password" description="Changing it signs you out on every device.">
          <Form submit="Change password" fields={[
            { name: "old_password", label: "Current password", type: "password", required: true },
            { name: "new_password", type: "password", required: true, help: "At least 10 characters." },
          ]} onSubmit={async (v) => {
            await post("auth/change-password/", v);
            leave();
          }} />
        </Section>
        <Section title="Two-step sign-in" description="A code from your phone as well as your password.">
          <TwoStep />
        </Section>
        <Section title="Other devices" description="Lost a phone or used a shared computer?">
          <p className="text-sm text-slate-600">Sign out everywhere, including here.</p>
          <Button variant="danger" onClick={() => post("auth/logout-all/").then(leave).catch((e) => setError(e.message))}>Sign out everywhere</Button>
          <ErrorNote message={error} />
        </Section>
      </main>
    </div>
  );
}
