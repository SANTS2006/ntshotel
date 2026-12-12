/**
 * API client. The short-lived access token is held in memory only. The refresh token is an HttpOnly cookie the server
 * sets, so no script can read it; localStorage only remembers that there may be a session worth restoring.
 */
import { platformHeader } from "./platformAccess";
const BASE = "/api/v1/";
const FLAG = "hh.signed-in";
const ours = () => ({ "X-Requested-With": "hh", ...platformHeader() }); // the server wants this before it will act on the cookie

try {
  sessionStorage.removeItem("hh.tokens"); // earlier versions kept both tokens here
} catch {
  /* storage unavailable */
}

export type Tokens = { access: string };
export type Row = Record<string, any>;

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public data?: any) {
    super(message);
  }
}

let held: Tokens | null = null;

export const tokens = {
  get: (): Tokens | null => held,
  set(value: Tokens | null) {
    held = value ? { access: value.access } : null;
    try {
      if (value) localStorage.setItem(FLAG, "1");
      else localStorage.removeItem(FLAG);
    } catch {
      /* storage unavailable: the user signs in again after a reload */
    }
  },
  /** Whether it is worth asking the server to restore a session. */
  remembered(): boolean {
    try {
      return !!localStorage.getItem(FLAG);
    } catch {
      return false;
    }
  },
};

function accountOf(access: string): string | undefined {
  try {
    return JSON.parse(atob(access.split(".")[1].replaceAll("-", "+").replaceAll("_", "/"))).user_id;
  } catch {
    return undefined;
  }
}

let onExpired: () => void = () => {};
export const setOnExpired = (fn: () => void) => (onExpired = fn);

let refreshing: Promise<boolean> | null = null;

// Refresh tokens rotate, so concurrent requests must share one refresh, and tabs must take turns.
export function refresh(): Promise<boolean> {
  const exchange = async () => {
    const res = await fetch(`${BASE}auth/refresh/`, { method: "POST", headers: ours() });
    if (res.status === 401) return false;
    // busy, restarting or unreachable: the session may be perfectly good, so do not throw it away
    if (!res.ok) throw new ApiError(res.status, "unavailable", "The server is busy. Try again in a moment.");
    const { access } = await res.json();
    const before = held && accountOf(held.access);
    // The cookie is shared by every tab. If someone else signed in meanwhile, never carry on as them unnoticed.
    if (before && accountOf(access) !== before) {
      held = null;
      location.reload();
      return false;
    }
    tokens.set({ access });
    return true;
  };
  refreshing ??= Promise.resolve(navigator.locks ? navigator.locks.request("hh.refresh", exchange) : exchange())
    .finally(() => (refreshing = null)) as Promise<boolean>;
  return refreshing;
}

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map(describe).join(" ");
  if (detail && typeof detail === "object")
    return Object.entries(detail)
      .map(([k, v]) => (k === "non_field_errors" || k === "detail" ? describe(v) : `${k.replaceAll("_", " ")}: ${describe(v)}`))
      .join("; ");
  return "Something went wrong.";
}

type Options = { method?: string; body?: unknown; auth?: boolean };

/** A body holding a file has to be sent as a multipart form. */
export function encode(body: unknown): BodyInit | undefined {
  if (body === undefined) return undefined;
  if (body instanceof FormData) return body;
  const values = Object.values(body as Row);
  if (!values.some((v) => v instanceof File)) return JSON.stringify(body);
  const form = new FormData();
  for (const [key, value] of Object.entries(body as Row))
    if (value !== undefined && value !== null) form.append(key, value instanceof File ? value : String(value));
  return form;
}

async function send(path: string, { method = "GET", body, auth = true }: Options): Promise<Response> {
  const headers: Record<string, string> = { ...ours() };
  const current = tokens.get();
  if (auth && current) headers.Authorization = `Bearer ${current.access}`;
  const payload = encode(body);
  if (typeof payload === "string") headers["Content-Type"] = "application/json";
  return fetch(BASE + path, { method, headers, body: payload });
}

async function request(path: string, options: Options = {}): Promise<Response> {
  let res: Response;
  try {
    res = await send(path, options);
    if (res.status === 401 && options.auth !== false && tokens.get()) {
      if (await refresh()) res = await send(path, options);
      if (res.status === 401) {
        tokens.set(null);
        onExpired();
      }
    }
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, "network", "Cannot reach the server.");
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    const err = data?.error;
    throw new ApiError(res.status, err?.code ?? "error", describe(err?.detail ?? data?.detail ?? `Request failed (${res.status}).`), err);
  }
  return res;
}

export async function api<T = any>(path: string, options?: Options): Promise<T> {
  const res = await request(path, options);
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const post = <T = any>(path: string, body: unknown = {}, auth = true) => api<T>(path, { method: "POST", body, auth });

/** Authenticated file download (a plain link could not send the token). */
export async function download(path: string, filename: string) {
  const blob = await (await request(path)).blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export const rows = (data: any): Row[] => (Array.isArray(data) ? data : (data?.results ?? []));
