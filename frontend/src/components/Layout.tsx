import { AnimatePresence, motion } from "framer-motion";
import { Bell, CalendarSearch, ChevronDown, ChevronRight, ExternalLink, LogOut, Menu as MenuIcon, PanelLeftClose, PanelLeftOpen, Search, UserRound, UsersRound, X } from "lucide-react";
import { Suspense, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { post, rows, tokens, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { BrandLogo } from "./Brand";
import { everyScreen, navigation, type NavItem } from "./nav";
import { Avatar, Button, Empty, ErrorNote, Menu, Modal, Skeleton, label, useData } from "./ui";

/** A boolean kept in this browser between visits. */
function useStored(key: string): [boolean, (value: boolean) => void] {
  const [value, setValue] = useState(() => {
    try { return localStorage.getItem(key) === "1"; } catch { return false; }
  });
  return [value, (next: boolean) => {
    setValue(next);
    try { localStorage.setItem(key, next ? "1" : "0"); } catch { /* private browsing */ }
  }];
}

/** Unread count, list and live push over the WebSocket (a fresh single-use ticket per connection). */
function Notifications() {
  const [open, setOpen] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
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

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !panel.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    window.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", away);
      window.removeEventListener("keydown", key);
    };
  }, [open]);

  const readAll = async () => {
    await post("notifications/read-all/");
    count.reload();
    list.reload();
  };

  return (
    <div className="relative" ref={panel}>
      <button type="button" aria-label="Notifications" aria-expanded={open} onClick={() => setOpen(!open)} className="relative rounded-lg p-2 text-slate-600 hover:bg-slate-100">
        <Bell className="size-5" />
        {!!count.data?.unread && (
          <span className="absolute right-0 top-0 min-w-4.5 rounded-full bg-rose-600 px-1 text-center text-[0.65rem] font-semibold leading-4.5 text-white ring-2 ring-white">{count.data.unread}</span>
        )}
      </button>
      {open && (
        <div className="fixed inset-x-3 top-16 z-30 flex max-h-[28rem] flex-col rounded-2xl border border-line bg-white shadow-float sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-96">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <p className="section-title">Notifications</p>
            <Button variant="ghost" size="sm" onClick={readAll}>Mark all as read</Button>
          </div>
          <div className="overflow-y-auto p-2">
            {rows(list.data).map((n) => (
              <div key={n.id} className="flex gap-3 rounded-xl px-3 py-2.5 text-sm hover:bg-slate-50">
                <span aria-hidden="true" className={`mt-1.5 size-2 shrink-0 rounded-full ${n.read_at ? "bg-slate-200" : "bg-accent"}`} />
                <div className={n.read_at ? "text-slate-500" : "font-medium"}>
                  <p>{n.title}</p>
                  {n.body && <p className="text-xs font-normal text-slate-500">{n.body}</p>}
                  {n.deliveries?.filter((d: Row) => d.status === "failed" || d.status === "skipped").map((d: Row) => (
                    <p key={d.channel} className="text-xs font-normal text-amber-700">Not sent by {d.channel}: {d.detail}</p>
                  ))}
                </div>
              </div>
            ))}
            {list.data && !rows(list.data).length && <p className="p-6 text-center text-sm text-slate-500">No notifications.</p>}
          </div>
        </div>
      )}
      <AnimatePresence>
        {live && (
          <motion.p role="status" initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
            className="fixed bottom-4 right-4 z-50 flex max-w-sm items-center gap-3 rounded-xl bg-ink px-4 py-3 text-sm text-white shadow-float">
            <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-gold" />{live}
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}

/** Ctrl+K: jump to a screen, or search reservations by name, phone, email or reference. */
function GoTo({ items, bookings }: { items: NavItem[]; bookings: boolean }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [at, setAt] = useState(0);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  const needle = text.trim();
  const found = [
    ...items.filter((i) => `${i.group} ${i.label}`.toLowerCase().includes(needle.toLowerCase())),
    ...(bookings && needle ? [{ to: `/app/reservations?search=${encodeURIComponent(needle)}`, label: `Search reservations for “${needle}”`, icon: CalendarSearch, group: "Search" }] : []),
  ];
  const close = () => (setOpen(false), setText(""), setAt(0));
  const go = (to: string) => (close(), navigate(to));

  return (
    <>
      <button type="button" onClick={() => setOpen(true)} aria-label="Search and go to"
        className="flex min-h-10 items-center gap-2 rounded-lg border border-line bg-canvas px-3 text-sm text-slate-500 transition hover:border-slate-300 sm:w-72">
        <Search className="size-4" />
        <span className="max-sm:hidden">Search or go to…</span>
        <kbd className="ml-auto rounded border border-line bg-white px-1.5 text-[0.65rem] font-medium max-sm:hidden">Ctrl K</kbd>
      </button>
      <Modal title="Go to" open={open} onClose={close}>
        <input autoFocus className="input" placeholder="Enter your search: a screen or a guest's name" aria-label="Type a screen or a guest's name" value={text}
          onChange={(e) => (setText(e.target.value), setAt(0))}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              setAt((n) => Math.max(0, Math.min(found.length - 1, n + (e.key === "ArrowDown" ? 1 : -1))));
            }
            if (e.key === "Enter" && found[at]) go(found[at].to);
          }} />
        <ul className="mt-3 max-h-80 overflow-y-auto">
          {found.map(({ to, label: name, icon: Icon, group }, i) => (
            <li key={to}>
              <button type="button" onClick={() => go(to)} onMouseEnter={() => setAt(i)}
                className={`flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm ${i === at ? "bg-slate-100" : ""}`}>
                <Icon className="size-4 text-slate-400" aria-hidden="true" />{name}
                <span className="ml-auto text-xs text-slate-400">{group}</span>
              </button>
            </li>
          ))}
          {!found.length && <li className="py-4 text-center text-sm text-slate-500">No screen matches.</li>}
        </ul>
      </Modal>
    </>
  );
}

export function Layout() {
  const { me, logout, can, switchRole } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState("");
  const roles = me?.roles ?? [];
  const changeRole = async (code: string) => {
    setSwitching(true);
    setSwitchError("");
    try {
      navigate("/app"); // the screen they were on may not belong to the new role
      await switchRole(code);
    } catch (e: any) {
      setSwitchError(e.message);
    } finally {
      setSwitching(false);
    }
  };
  const [rail, setRail] = useStored("hh.sidebar-rail");
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  const location = useLocation();
  useEffect(() => setOpen(false), [location.pathname]);
  const platform = !!me?.is_platform_admin;
  const groups = navigation(me, can);
  const items = groups.flatMap((g) => g.items);
  const here = [...items].sort((a, b) => b.to.length - a.to.length)
    .find((i) => location.pathname === i.to || location.pathname.startsWith(`${i.to}/`));
  const name = me?.full_name || me?.email || "";
  // a typed or bookmarked address for a screen this role does not have is not opened at all
  const under = (to: string) => location.pathname === to || location.pathname.startsWith(`${to}/`);
  const barred = [everyScreen(), items.map((i) => i.to)]
    .map((list) => list.some((to) => to !== "/app" && under(to)))
    .reduce((exists, mine) => exists && !mine);
  // the session only carries the web code; the public profile has the name people know the hotel by
  const hotel = useData<{ name?: string }>(!platform && me?.tenant ? `public/hotels/${me.tenant}/` : null);
  const hotelName = hotel.data?.name || label(me?.tenant ?? "");
  const narrow = rail && !open;

  return (
    <div className="flex min-h-screen">
      <a href="#content" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-white focus:px-3 focus:py-2 focus:shadow-float">Skip to content</a>
      {open && <div className="fixed inset-0 z-30 bg-ink/50 lg:hidden" aria-hidden="true" onClick={() => setOpen(false)} />}
      <nav aria-label="Main"
        className={`${open ? "fixed inset-y-0 left-0 z-40 flex w-72 max-w-[85vw]" : "hidden"} flex-col bg-ink text-slate-300 lg:sticky lg:top-0 lg:z-20 lg:flex lg:h-screen lg:shrink-0 lg:transition-[width] lg:duration-200 ${narrow ? "lg:w-[4.5rem]" : "lg:w-64"}`}>
        <div className={`flex h-16 shrink-0 items-center gap-3 border-b border-white/10 px-4 ${narrow ? "lg:justify-center lg:px-2" : ""}`}>
          <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-white p-1"><BrandLogo className="size-7" /></span>
          <span className={`min-w-0 ${narrow ? "lg:sr-only" : ""}`}>
            <span className="block truncate text-sm font-semibold tracking-wide text-white">{platform ? "NTSHOTEL" : hotelName}</span>
            <span className="block text-[0.65rem] uppercase tracking-[0.18em] text-gold">{platform ? "Platform" : "NTSHOTEL"}</span>
          </span>
          <button type="button" className="ml-auto rounded-lg p-1.5 hover:bg-white/10 lg:hidden" aria-label="Close menu" onClick={() => setOpen(false)}><X className="size-5" /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3 [scrollbar-color:rgb(255_255_255/0.2)_transparent] [scrollbar-width:thin]">
          {groups.map(({ group, items: list }) => {
            const folded = !narrow && closed[group] && !list.includes(here!);
            return (
              <div key={group} className="mb-2">
                {group !== "Overview" && (narrow
                  ? <div className="mx-3 my-2 border-t border-white/10" aria-hidden="true" />
                  : (
                    <button type="button" aria-expanded={!folded} onClick={() => setClosed({ ...closed, [group]: !closed[group] })}
                      className="flex w-full items-center justify-between rounded-md px-3 py-1.5 text-[0.65rem] font-semibold uppercase tracking-[0.16em] text-slate-400 hover:text-white">
                      {group}
                      <ChevronDown className={`size-3.5 transition-transform ${folded ? "-rotate-90" : ""}`} aria-hidden="true" />
                    </button>
                  ))}
                {!folded && list.map(({ to, label: text, icon: Icon }) => (
                  <NavLink key={to} to={to} end={to === "/app"} title={narrow ? text : undefined}
                    className={({ isActive }) => `group relative flex items-center gap-3 rounded-lg px-3 py-2 text-[0.8125rem] font-medium transition-colors ${narrow ? "lg:justify-center lg:px-0" : ""} ${isActive ? "bg-white/10 text-white before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:rounded-full before:bg-gold" : "hover:bg-white/5 hover:text-white"}`}>
                    <Icon className="size-4.5 shrink-0 opacity-80" aria-hidden="true" />
                    <span className={`truncate ${narrow ? "lg:sr-only" : ""}`}>{text}</span>
                  </NavLink>
                ))}
              </div>
            );
          })}
        </div>
        <button type="button" onClick={() => setRail(!rail)} aria-label={rail ? "Expand sidebar" : "Collapse sidebar"}
          className={`hidden h-12 shrink-0 items-center gap-3 border-t border-white/10 px-6 text-xs font-medium hover:bg-white/5 hover:text-white lg:flex ${narrow ? "justify-center !px-0" : ""}`}>
          {rail ? <PanelLeftOpen className="size-4.5" /> : <><PanelLeftClose className="size-4.5" /> Collapse</>}
        </button>
      </nav>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-line bg-white/90 px-4 backdrop-blur sm:px-6">
          <button type="button" className="rounded-lg p-2 hover:bg-slate-100 lg:hidden" aria-label="Open menu" onClick={() => setOpen(true)}><MenuIcon className="size-5" /></button>
          <nav aria-label="Breadcrumb" className="min-w-0 max-md:hidden">
            <ol className="flex items-center gap-1.5 text-sm text-slate-500">
              <li className="truncate">{platform ? "Platform" : hotelName}</li>
              {here && here.group !== "Overview" && here.group !== here.label && !(platform && here.group === "Platform") && <><ChevronRight className="size-3.5 shrink-0" aria-hidden="true" /><li>{here.group}</li></>}
              {here && <><ChevronRight className="size-3.5 shrink-0" aria-hidden="true" /><li aria-current="page" className="truncate font-medium text-ink">{here.label}</li></>}
            </ol>
          </nav>
          <div className="ml-auto flex items-center gap-1 sm:gap-2">
            <GoTo items={items} bookings={!platform && can("reservations.view")} />
            {roles.length > 1 && (
              <label className="flex items-center gap-2 text-sm text-slate-500">
                <UsersRound className="size-4 max-sm:hidden" aria-hidden="true" />
                <select aria-label="Active role" title="Switch role" className="input !min-h-10 !w-auto max-w-32 !py-1.5 font-medium text-ink sm:max-w-52"
                  value={me!.role ?? ""} disabled={switching} onChange={(e) => changeRole(e.target.value)}>
                  {roles.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}
                </select>
              </label>
            )}
            {!platform && me?.tenant && (
              <Link to={`/hotels/${me.tenant}`} title="View the hotel website" aria-label="View the hotel website" className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 max-sm:hidden"><ExternalLink className="size-5" /></Link>
            )}
            {!platform && <Notifications key={me?.role ?? ""} />}
            <Menu label="Account menu" triggerClass="flex items-center gap-2 rounded-lg py-1 pl-1 pr-2 hover:bg-slate-100"
              trigger={<><Avatar name={name} className="size-8 !bg-ink !text-white" /><span className="max-w-40 truncate text-sm font-medium max-md:sr-only">{name}</span><ChevronDown className="size-4 text-slate-400 max-md:hidden" /></>}>
              <Link to="/account"><UserRound className="size-4" /> Your account</Link>
              <Button variant="ghost" onClick={logout}><LogOut className="size-4" /> Sign out</Button>
            </Menu>
          </div>
        </header>
        <main id="content" className="mx-auto w-full max-w-[96rem] flex-1 p-4 sm:p-6 lg:p-8">
          {switchError && <div className="mb-4"><ErrorNote message={switchError} /></div>}
          {/* keyed by role: every screen starts again with what the new role may see */}
          {barred
            ? <Empty title="This screen is not part of your current role." />
            : <Suspense fallback={<Skeleton />}><Outlet key={me?.role ?? ""} /></Suspense>}
        </main>
      </div>
    </div>
  );
}
