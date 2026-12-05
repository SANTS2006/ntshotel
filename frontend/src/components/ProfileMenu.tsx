/** Who is signed in: their picture, name and role, the roles they can switch to, their account and sign out. */
import { Check, ChevronDown, LogOut, UserRound } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { isCustomer, useAuth, type Me } from "../lib/auth";
import { Avatar, ErrorNote, Menu } from "./ui";

export const displayName = (me: Me) => me.full_name || me.email;
export const roleName = (me: Me) => (me.is_platform_admin ? "Platform administrator" : isCustomer(me) ? "Guest" : me.role_name || "Staff");

/** `top` is the round button in a page header; `sidebar` is the block at the foot of the navigation. */
export function ProfileMenu({ place = "top", narrow }: { place?: "top" | "sidebar"; narrow?: boolean }) {
  const { me, logout, switchRole } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!me) return null;
  const name = displayName(me);
  const roles = me.roles ?? [];
  const sidebar = place === "sidebar";

  const change = async (code: string) => {
    if (code === me.role || busy) return;
    setBusy(true);
    setError("");
    try {
      navigate("/app"); // the screen they were on may not belong to the new role
      await switchRole(code);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const trigger = sidebar ? (
    <>
      <Avatar name={name} src={me.avatar} className="size-10 !bg-white/10 !text-white ring-2 ring-white/15" />
      <span className={`min-w-0 flex-1 ${narrow ? "lg:hidden" : ""}`}>
        <span className="block truncate text-sm font-semibold text-white">{name}</span>
        <span className="block truncate text-xs text-slate-400">{me.email}</span>
        <span className="mt-1 inline-block max-w-full truncate rounded-full bg-white/10 px-2 py-0.5 text-[0.65rem] font-semibold uppercase tracking-wide text-gold">{roleName(me)}</span>
      </span>
    </>
  ) : (
    <>
      <Avatar name={name} src={me.avatar} className="size-9" />
      <span className="min-w-0 text-left leading-tight max-md:sr-only">
        <span className="block max-w-40 truncate text-sm font-semibold text-ink">{name}</span>
        <span className="block max-w-40 truncate text-xs text-slate-500">{roleName(me)}</span>
      </span>
      <ChevronDown className="size-4 text-slate-400 max-md:hidden" aria-hidden="true" />
    </>
  );

  return (
    <>
      <Menu label={sidebar ? "Your profile" : "Account menu"} panelClass="w-72 max-w-[calc(100vw-1rem)]" align={sidebar ? "left" : "right"}
        triggerClass={sidebar
          ? `flex w-full items-center gap-3 rounded-xl p-2 text-left transition hover:bg-white/5 ${narrow ? "lg:justify-center" : ""}`
          : "flex items-center gap-2.5 rounded-xl py-1 pl-1 pr-2 hover:bg-slate-100"}
        trigger={trigger}>
        <div className="flex items-center gap-3 border-b border-line px-2 pb-3 pt-1.5">
          <Avatar name={name} src={me.avatar} className="size-12 !text-sm" />
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-ink">{name}</p>
            <p className="truncate text-xs text-slate-500">{me.email}</p>
            <p className="mt-1 text-xs font-semibold text-brand">{roleName(me)}</p>
          </div>
        </div>
        {roles.length > 1 && (
          <div role="group" aria-label="Switch role" className="flex flex-col gap-0.5 border-b border-line py-2">
            <p className="eyebrow px-3 pb-1">Switch role</p>
            {roles.map((r) => (
              <button key={r.code} type="button" aria-pressed={r.code === me.role} disabled={busy} onClick={() => change(r.code)}
                className={`flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-slate-100 ${r.code === me.role ? "bg-slate-100 font-semibold text-ink" : "text-slate-600"}`}>
                {r.name}
                {r.code === me.role && <Check className="size-4 text-brand" aria-hidden="true" />}
              </button>
            ))}
          </div>
        )}
        <Link to="/account" className="mt-1"><UserRound className="size-4" aria-hidden="true" /> Your account</Link>
        <button type="button" onClick={logout} className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-rose-700 hover:bg-rose-50">
          <LogOut className="size-4" aria-hidden="true" /> Sign out
        </button>
      </Menu>
      {error && <div className="fixed bottom-4 left-4 z-50 max-w-sm"><ErrorNote message={error} /></div>}
    </>
  );
}
