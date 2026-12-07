/** Google Identity Services. Shown only when the server has a client id; the server verifies the token. */
import { useEffect, useRef, useState } from "react";
import { ApiError, post } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Form, useData } from "./ui";

const SCRIPT = "https://accounts.google.com/gsi/client";

function loadScript() {
  return new Promise<void>((resolve, reject) => {
    if ((window as any).google?.accounts) return resolve();
    const tag = document.createElement("script");
    tag.src = SCRIPT;
    tag.async = true;
    tag.onload = () => resolve();
    tag.onerror = () => (tag.remove(), reject(new Error("Google sign-in could not be loaded.")));
    document.head.appendChild(tag);
  });
}

export function GoogleButton({ tenant, onDone }: { tenant: string; onDone: () => void }) {
  const { adopt } = useAuth();
  const config = useData<{ client_id: string }>("auth/google/config/");
  const target = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");
  const [needsTerms, setNeedsTerms] = useState("");
  const [needsCode, setNeedsCode] = useState("");

  const send = async (body: Record<string, unknown>) => {
    await adopt(await post("auth/google/", { tenant, ...body }, false));
    onDone();
  };

  const signIn = async (credential: string, accept_terms = false) => {
    setError("");
    try {
      await send({ credential, accept_terms });
    } catch (e) {
      if (e instanceof ApiError && e.code === "terms_required") setNeedsTerms(credential);
      else if (e instanceof ApiError && e.code === "mfa_required") setNeedsCode(credential);
      else setError((e as Error).message);
    }
  };

  const clientId = config.data?.client_id;
  useEffect(() => {
    if (!clientId) return;
    loadScript()
      .then(() => {
        const id = (window as any).google.accounts.id;
        id.initialize({ client_id: clientId, callback: (r: { credential: string }) => signIn(r.credential) });
        if (target.current) id.renderButton(target.current, { theme: "outline", size: "large", shape: "pill", text: "continue_with", logo_alignment: "left", width: 300 });
      })
      .catch((e) => setError(e.message));
  }, [clientId, tenant]);

  if (!clientId) return null;
  return (
    <div className="mt-5 flex flex-col items-center gap-3 border-t border-line pt-5">
      <p className="text-xs font-medium uppercase tracking-wider text-slate-400">or continue with</p>
      <div ref={target} className="flex min-h-11 w-full justify-center overflow-hidden rounded-full [&>div]:rounded-full [&_iframe]:rounded-full" />
      {needsTerms && (
        <div className="text-sm">
          <p className="mb-2">New here. Creating an account means you accept the Terms and Conditions and Privacy Policy.</p>
          <Button onClick={() => signIn(needsTerms, true)}>Accept and create my account</Button>
        </div>
      )}
      {needsCode && (
        <Form submit="Continue" fields={[{ name: "otp", label: "Authenticator code", required: true }]}
          onSubmit={(v) => send({ credential: needsCode, otp: v.otp })} />
      )}
      <ErrorNote message={error} />
    </div>
  );
}
