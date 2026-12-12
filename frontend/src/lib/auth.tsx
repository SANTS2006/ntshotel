import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { inPlatformArea } from "./platformAccess";
import { useLocation, useNavigate } from "react-router-dom";
import { SigningOut } from "../components/Loader";
import { api, post, refresh, setOnExpired, tokens, type Tokens } from "./api";

export type Me = {
  id: string;
  email: string;
  full_name: string;
  avatar?: string | null;
  tenant: string | null;
  branch: string | null;
  role: string | null;
  role_name?: string | null;
  /** every role they can switch between; only `role` grants anything */
  roles?: { code: string; name: string }[];
  permissions: string[];
  is_platform_admin: boolean;
  billing_locked?: boolean; // the hotel is paused for non-payment: only its administrator reaches billing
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
  /** True from the moment someone asks to sign out until the server has answered. */
  signingOut: boolean;
  /** Where someone who has just signed out is being taken: the website of the company they were signed in to. */
  exit: string | null;
  /** Run a request that ends the session, showing that signing out is under way. */
  endSession(request: () => Promise<unknown>): Promise<void>;
  /** Take an account the server just returned as the current one. */
  update(me: Me): void;
  /** Sign in with tokens another sign-in method returned. */
  adopt(pair: Tokens): Promise<void>;
  /** UI convenience only: the server enforces every permission. */
  can(...codes: string[]): boolean;
};

/** Someone with a guest account at a hotel: no staff role and not a platform administrator. */
export const isCustomer = (me: Me | null) => !!me?.id && !me.role && !me.is_platform_admin;

/** The public website of a hotel, or the platform's own for an account that belongs to no hotel. */
export const websiteOf = (me: { tenant: string | null; is_platform_admin?: boolean } | null) =>
  me?.tenant && !me.is_platform_admin ? `/hotels/${me.tenant}` : "/";

const Context = createContext<Auth>(null!);
export const useAuth = () => useContext(Context);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [signingOut, setSigningOut] = useState(false);
  const [exit, setExit] = useState<string | null>(null);
  const navigate = useNavigate();
  const { pathname } = useLocation();
  useEffect(() => {
    if (exit === pathname) setExit(null); // arrived: a later visit to a private page asks for sign-in again
  }, [exit, pathname]);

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

  const endSession = async (request: () => Promise<unknown>) => {
    setSigningOut(true);
    const site = websiteOf(me);
    try {
      await request();
      setExit(site); // the sign-in guards read this, so they do not send them to the form first
      forget();
      // leaving the platform area: its secret address is already dead, so go to the public site with a clean load
      if (inPlatformArea()) { window.location.replace("/"); return; }
      navigate(site, { replace: true });
    } finally {
      setSigningOut(false);
    }
  };

  // signing out of this browser goes ahead even if the server cannot be reached
  const logout = () => endSession(() => post("auth/logout/", {}, false).catch(() => {}));

  const forget = () => {
    tokens.set(null);
    setMe(null);
  };

  const can = (...codes: string[]) => !!me && (me.is_platform_admin || codes.some((c) => me.permissions.includes(c)));

  return (
    <Context.Provider value={{ me, loading, login, switchRole, logout, signingOut, exit, endSession, forget, update: setMe, reload: load, adopt, can: isCustomer(me) ? () => false : can }}>
      {children}
      {signingOut && <SigningOut />}
    </Context.Provider>
  );
}
