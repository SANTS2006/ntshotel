/** A tiny fake API: tests list the responses and read back what was sent. */
import { vi } from "vitest";

export type Call = { method: string; path: string; body: any; auth: string | null };
type Reply = unknown | ((call: Call) => unknown);

export const respond = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

export function fakeApi(routes: Record<string, Reply>) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const headers = (init.headers ?? {}) as Record<string, string>;
    const call: Call = {
      method: init.method ?? "GET",
      path: url.replace("/api/v1/", ""),
      body: typeof init.body === "string" ? JSON.parse(init.body) : init.body,
      auth: headers.Authorization ?? null,
    };
    calls.push(call);
    const key = `${call.method} ${call.path.split("?")[0]}`;
    if (!(key in routes)) return respond(404, { error: { detail: `no fake for ${key}` } });
    const reply = routes[key];
    const value = await (typeof reply === "function" ? (reply as (c: Call) => unknown)(call) : reply);
    return value instanceof Response ? value : respond(200, value);
  });
  return calls;
}
