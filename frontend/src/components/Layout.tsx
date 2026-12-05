import { AnimatePresence, motion } from "framer-motion";
import { Banknote, Bell, BedDouble, CalendarCheck, Clock, FileBarChart, Globe, LayoutDashboard, LogOut, Menu, ScrollText, Settings, ShieldCheck, Users, Wallet, X } from "lucide-react";
import { Suspense, useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { post, rows, tokens, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { RESOURCES } from "../modules";
import { BrandLogo } from "./Brand";
import { Button, Spinner, useData } from "./ui";

/** Unread count, list and live push over the WebSocket (a fresh single-use ticket per connection). */
function Notifications() {
  const [open, setOpen] = useState(false);
  const count = useData<{ unread: number }>("notifications/unread-count/");
  const list = useData(open ? "notifications/" : null);
  const [live, setLive] = useState("");

  useEffect(() => {
    let socket: WebSocket | null = null;
    let timer: number | undefined;
    let stopped = false;
    const connect = async () => {
      if (stopped || !tokens.get()) return;
      try {
        const { ticket, path } = await post("notifications/ws-ticket/");
        if (stopped) return;
        socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}?ticket=${ticket}`);
        socket.onmessage = (event) => {
          const data = JSON.parse(event.data);
          setLive(data.title ?? data.notification?.title ?? "New notification");
          count.reload();
          list.reload();
        };
        socket.onclose = () => {
          if (!stopped) timer = window.setTimeout(connect, 15_000);
        };
      } catch {
        timer = window.setTimeout(connect, 30_000);
      }
    };
    connect();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      socket?.close();
    };
  }, [count.reload, list.reload]);

  useEffect(() => {
    if (!live) return;
    const timer = window.setTimeout(() => setLive(""), 5000);
    return () => window.clearTimeout(timer);
  }, [live]);

  const readAll = async () => {
    await post("notifications/read-all/");
    count.reload();
    list.reload();
  };

  return (
    <div className="relative">
      <button type="button" aria-label="Notifications" aria-expanded={open} onClick={() => setOpen(!open)} className="relative rounded-lg p-2 hover:bg-slate-100">
        <Bell className="size-5" />
        {!!count.data?.unread && (
          <span className="absolute -right-0.5 -top-0.5 rounded-full bg-rose-600 px-1.5 text-xs text-white">{count.data.unread}</span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-30 mt-2 max-h-96 w-80 overflow-y-auto rounded-xl border border-slate-200 bg-white p-2 shadow-xl">
          <Button variant="secondary" className="mb-2 w-full" onClick={readAll}>Mark all as read</Button>
          {rows(list.data).map((n) => (
            <div key={n.id} className={`rounded-lg px-3 py-2 text-sm ${n.read_at ? "text-slate-500" : "bg-slate-50 font-medium"}`}>
              <p>{n.title}</p>
              {n.body && <p className="text-xs text-slate-500">{n.body}</p>}
              {n.deliveries?.filter((d: Row) => d.status === "failed" || d.status === "skipped").map((d: Row) => (
                <p key={d.channel} className="text-xs font-normal text-amber-700">Not sent by {d.channel}: {d.detail}</p>
              ))}
            </div>
          ))}
          {list.data && !rows(list.data).length && <p className="p-3 text-center text-sm text-slate-500">No notifications.</p>}
        </div>
      )}
      <AnimatePresence>
        {live && (
          <motion.p role="status" initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
            className="fixed bottom-4 right-4 z-50 rounded-lg bg-slate-900 px-4 py-3 text-sm text-white shadow-lg">
            {live}
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}

export function Layout() {
  const { me, logout, can } = useAuth();
  const [open, setOpen] = useState(false);
  const location = useLocation();
  useEffect(() => setOpen(false), [location.pathname]);
  const platform = !!me?.is_platform_admin;

  const main = [
    { to: "/app", label: "Dashboard", icon: LayoutDashboard, show: true },
    { to: "/app/reservations", label: "Reservations", icon: CalendarCheck, show: !platform && can("reservations.view") },
    { to: "/app/groups", label: "Group bookings", icon: Users, show: !platform && can("reservations.view") },
    { to: "/app/shifts", label: "Cashier shift", icon: Wallet, show: !platform && can("shifts.manage", "payments.view_all") },
    { to: "/app/withdrawals", label: "Withdrawals", icon: Banknote, show: !platform && !me?.branch && can("payments.withdraw") },
    { to: "/app/reports", label: "Reports", icon: FileBarChart, show: !platform && can("reports.view_all", "reports.view_branch", "accounting.view", "inventory.manage", "staff.manage", "housekeeping.manage", "maintenance.manage", "payroll.view_all") },
    { to: "/app/my-work", label: "My work", icon: Clock, show: !platform },
    { to: "/app/website", label: "Website", icon: Globe, show: !platform && !me?.branch && can("website.manage", "settings.manage") },
    { to: "/app/privacy", label: "Guest privacy", icon: ShieldCheck, show: !platform && !me?.branch && can("settings.manage") },
    { to: "/app/platform-pages", label: "Privacy and terms", icon: ShieldCheck, show: platform },
    { to: "/app/audit", label: "Audit log", icon: ScrollText, show: platform || can("audit.view") },
    { to: "/app/settings", label: "Settings", icon: Settings, show: !platform && !me?.branch && can("settings.manage") },
  ];
  const visible = RESOURCES.filter((r) => (r.perms.includes("platform") ? platform : !platform && can(...r.perms)));
  const groups = [...new Set(visible.map((r) => r.group))];
  const link = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm ${isActive ? "bg-brand text-white" : "text-slate-700 hover:bg-slate-100"}`;

  return (
    <div className="flex min-h-screen">
      <nav aria-label="Main" className={`${open ? "fixed inset-0 z-30 block" : "hidden"} w-full overflow-y-auto border-r border-slate-200 bg-white p-3 md:sticky md:top-0 md:block md:h-screen md:w-60 md:shrink-0`}>
        <div className="mb-4 flex items-center justify-between px-2">
          <span className="flex items-center gap-2 font-semibold"><BrandLogo /> {platform ? "NTSHOTEL" : me?.tenant}</span>
          <button type="button" className="md:hidden" aria-label="Close menu" onClick={() => setOpen(false)}><X className="size-5" /></button>
        </div>
        {main.filter((m) => m.show).map(({ to, label, icon: Icon }) => (
          <NavLink key={to} to={to} end={to === "/app"} className={link}><Icon className="size-4" /> {label}</NavLink>
        ))}
        {groups.map((group) => (
          <div key={group} className="mt-4">
            <p className="mb-1 px-3 text-xs font-semibold uppercase tracking-wide text-slate-400">{group}</p>
            {visible.filter((r) => r.group === group).map((r) => (
              <NavLink key={r.slug} to={`/app/${r.slug}`} className={link}>{r.slug === "rooms" && <BedDouble className="size-4" />}{r.title}</NavLink>
            ))}
          </div>
        ))}
      </nav>
      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex items-center justify-between border-b border-slate-200 bg-white/90 px-4 py-2 backdrop-blur">
          <button type="button" className="md:hidden" aria-label="Open menu" onClick={() => setOpen(true)}><Menu className="size-5" /></button>
          <Link to="/account" title="Your account" className="ml-auto mr-2 text-sm text-slate-600 hover:underline">{me?.full_name || me?.email}</Link>
          {!platform && <Notifications />}
          <button type="button" aria-label="Sign out" onClick={logout} className="rounded-lg p-2 hover:bg-slate-100"><LogOut className="size-5" /></button>
        </header>
        <main className="p-4 md:p-6"><Suspense fallback={<Spinner />}><Outlet /></Suspense></main>
      </div>
    </div>
  );
}
