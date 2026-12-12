/** The platform admin area lives under a secret address: /<32 letters and digits>/... The server makes the secret, keeps only
 *  its hash, expires it and revokes it at sign-out. Here it is read from the address bar once and kept in a closure, never in
 *  storage, state or the console. Every API call carries it in a header, never in an API URL. */
const SHAPE = /^[A-Za-z0-9]{32}$/;

const first = window.location.pathname.split("/")[1] ?? "";
const code: string = SHAPE.test(first) ? first : "";

/** The address prefix to give the router, or undefined on ordinary pages. */
export const platformBase = (): string | undefined => (code ? `/${code}` : undefined);

/** Header(s) to add to every request while inside the platform area. */
export const platformHeader = (): Record<string, string> => (code ? { "X-Platform-Access": code } : {});

export const inPlatformArea = () => !!code;

/** Is the address in the bar still good? false means show an ordinary 404. */
export async function addressIsLive(): Promise<boolean> {
  if (!code) return true;
  try {
    const res = await fetch("/api/v1/auth/platform-access/check/", { headers: { ...platformHeader(), "X-Requested-With": "hh" } });
    return res.status === 204;
  } catch {
    return true; // cannot reach the server: let the app show its own connection message
  }
}

/** Ask the server for a new secret and go to its sign-in page. The secret is used once, in the address, and not kept. */
export async function openPlatformDoor(): Promise<void> {
  const res = await fetch("/api/v1/auth/platform-access/", { method: "POST", headers: { "X-Requested-With": "hh" }, cache: "no-store" });
  if (!res.ok) return;
  const { code: fresh } = await res.json();
  if (typeof fresh === "string" && SHAPE.test(fresh)) window.location.assign(`/${fresh}/platform-login`);
}
