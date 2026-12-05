import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, post, refresh, setOnExpired, tokens, type Tokens } from "./api";

export type Me = {
  id: string;
  email: string;
  full_name: string;
  tenant: string | null;
  branch: string | null;
  role: string | null;
  role_name?: string | null;
  /** every role they can switch between; only `role` grants anything */
  roles?: { code: string; name: string }[];
  permissions: string[];
  is_platform_admin: boolean;
  must_change_password: boolean;
  phone?: string;
  mfa_enabled?: boolean;
  two_step_required?: boolean;
};

type Auth = {
  me: Me | null;
  loading: boolean;
  login(email: string, password: string, tenant: string, otp?: string): Promise<void>;
  /** Act in another of your own roles. */
  switchRole(code: string): Promise<void>;
  /** Drop the session in this browser without telling the server (it has already revoked it). */
  forget(): void;
  /** Read the signed-in account again after it changed. */
  reload(): Promise<void>;
  logout(): Promise<void>;
  /** Sign in with tokens another sign-in method returned. */
  adopt(pair: Tokens): Promise<void>;
  /** UI convenience only: the server enforces every permission. */
  can(...codes: string[]): boolean;
};

const Context = createContext<Auth>(null!);
export const useAuth = () => useContext(Context);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    // after a reload there is no access token in memory: restore it from the cookie
    // forget the session only when the server refuses it; after a network error the next load tries again
    if (!tokens.get() && tokens.remembered() && (await refresh().catch(() => null)) === false) tokens.set(null);
    setMe(tokens.get() ? await api<Me>("auth/me/").catch(() => null) : null);
    setLoading(false);
  }, []);

  useEffect(() => {
    setOnExpired(() => setMe(null));
    load();
  }, [load]);

  const login = async (email: string, password: string, tenant: string, otp?: string) => {
    const data = await post("auth/login/", { email, password, tenant, ...(otp ? { otp } : {}) }, false);
    tokens.set({ access: data.access });
    setMe(await api<Me>("auth/me/"));
  };

  const adopt = async (pair: Tokens) => {
    tokens.set(pair);
    setMe(await api<Me>("auth/me/"));
  };

  const switchRole = async (role: string) => setMe(await post<Me>("auth/switch-role/", { role }));

  const logout = async () => {
    await post("auth/logout/", {}, false).catch(() => {});
    forget();
  };

  const forget = () => {
    tokens.set(null);
    setMe(null);
  };

  const can = (...codes: string[]) => !!me && (me.is_platform_admin || codes.some((c) => me.permissions.includes(c)));
  const isCustomer = me && !me.role && !me.is_platform_admin;

  return (
    <Context.Provider value={{ me, loading, login, switchRole, logout, forget, reload: load, adopt, can: isCustomer ? () => false : can }}>{children}</Context.Provider>
  );
}
