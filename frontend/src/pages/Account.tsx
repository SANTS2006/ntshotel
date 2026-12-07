/** What a signed-in person manages for themselves: details, password, two-step sign-in and other sessions. */
import { ArrowLeft, Camera, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { Link, Navigate } from "react-router-dom";
import { api, post } from "../lib/api";
import { useAuth, type Me } from "../lib/auth";
import { BrandLogo, useHotelBrand } from "../components/Brand";
import { Loader } from "../components/Loader";
import { ProfileMenu, roleName } from "../components/ProfileMenu";
import { ThemeToggle } from "../components/ThemeToggle";
import { Avatar, Button, ErrorNote, Form, Notice, Section, Spinner, confirmAction } from "../components/ui";
import { ChangePassword } from "./Auth";
import { MyData } from "./GuestPrivacy";
import { NotificationChoices } from "./NotificationChoices";

/** Upload, change or remove the picture shown on every profile icon. */
function ProfilePicture() {
  const { me, update } = useAuth();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  const run = async (request: () => Promise<Me>, message: string) => {
    setBusy(true);
    setError("");
    setDone("");
    try {
      update(await request());
      setDone(message);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const upload = (file?: File) => {
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) return setError("Image must be 5 MB or smaller.");
    const body = new FormData();
    body.append("avatar", file);
    void run(() => api<Me>("auth/me/avatar/", { method: "POST", body }), "Picture saved.");
  };
  const remove = async () => {
    if (await confirmAction("Remove your profile picture?", "Remove picture"))
      void run(() => api<Me>("auth/me/avatar/", { method: "DELETE" }), "Picture removed.");
  };

  return (
    <>
      <div className="flex flex-wrap items-center gap-5">
        <span className="relative">
          <Avatar name={me!.full_name || me!.email} src={me!.avatar} className="size-24 !text-2xl" />
          {busy && <span className="absolute inset-0 flex items-center justify-center rounded-full bg-surface/80"><Loader compact /></span>}
        </span>
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2">
            <Button busy={busy} onClick={() => input.current?.click()}><Camera className="size-4" aria-hidden="true" /> {me!.avatar ? "Change picture" : "Upload picture"}</Button>
            {me!.avatar && <Button variant="danger" disabled={busy} onClick={remove}><Trash2 className="size-4" aria-hidden="true" /> Remove</Button>}
          </div>
          <p className="text-xs text-slate-500">JPEG, PNG or WebP, up to 5 MB. It is cropped to a square.</p>
        </div>
        <input ref={input} type="file" aria-label="Choose a profile picture" accept="image/jpeg,image/png,image/webp" className="sr-only" tabIndex={-1}
          onChange={(e) => {
            upload(e.target.files?.[0]);
            e.target.value = ""; // so the same file can be chosen again
          }} />
      </div>
      {done && <Notice>{done}</Notice>}
      <ErrorNote message={error} />
    </>
  );
}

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
        <img alt="Authenticator QR code" className="qr size-52 rounded-lg p-2" src={`data:image/svg+xml;utf8,${encodeURIComponent(setup.qr_svg)}`} />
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
  const { me, loading, forget, reload, endSession, exit } = useAuth();
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [signedOut, setSignedOut] = useState("");
  useHotelBrand(me?.is_platform_admin ? null : me?.tenant);

  const signInPath = exit || signedOut || "/login";
  if (loading) return <Spinner />;
  if (!me) return <Navigate to={signInPath} replace />;
  if (me.must_change_password) return <ChangePassword />;

  // set before the session goes, so the redirect keeps them with their hotel
  const away = () => setSignedOut(me.tenant ? `/login?hotel=${me.tenant}` : "/login");

  return (
    <div className="min-h-screen">
      <header className="border-b border-line bg-surface">
        <div className="mx-auto flex h-16 w-[90%] max-w-none items-center justify-between">
          <Link className="link inline-flex items-center gap-2 text-sm" to="/app"><ArrowLeft className="size-4" aria-hidden="true" />Back</Link>
          <div className="flex items-center gap-2">
            <BrandLogo className="size-9" />
            <ThemeToggle />
            <ProfileMenu />
          </div>
        </div>
      </header>
      <main className="mx-auto w-[90%] max-w-none py-8">
        <div className="mb-8 flex items-center gap-4">
          <Avatar name={me.full_name || me.email} src={me.avatar} className="size-14 !text-base" />
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-tight">Your account</h1>
            <p className="break-all text-sm text-slate-500">{me.email} · <span className="font-medium text-brand">{roleName(me)}</span></p>
          </div>
        </div>
        {me.two_step_required && !me.mfa_enabled && (
          <div className="mb-6"><Notice>Your role requires two-step sign-in. Turn it on below to continue.</Notice></div>
        )}
        <Section title="Profile picture" description="Shown on your profile icon throughout the system.">
          <ProfilePicture />
        </Section>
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
            away();
            forget();
          }} />
        </Section>
        <Section title="Two-step sign-in" description="A code from your phone as well as your password.">
          <TwoStep />
        </Section>
        <Section title="Other devices" description="Lost a phone or used a shared computer?">
          <p className="text-sm text-slate-600">Sign out everywhere, including here.</p>
          <Button variant="danger" onClick={() => endSession(() => post("auth/logout-all/")).catch((e) => setError(e.message))}>Sign out everywhere</Button>
          <ErrorNote message={error} />
        </Section>
      </main>
    </div>
  );
}
