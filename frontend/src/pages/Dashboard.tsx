import { motion } from "framer-motion";
import {
  AlertTriangle, ArrowUpRight, Banknote, BedDouble, Brush, Building2, CalendarCheck, CalendarPlus, ClipboardList,
  DatabaseBackup, FileBarChart, LogIn, LogOut, MessageSquare, Receipt, Star, Users, UtensilsCrossed, Wallet, Wrench, type LucideIcon,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Sparkline, StatusBar, TrendChart } from "../components/charts";
import { Badge, Empty, ErrorNote, PageHeader, Skeleton, label, useData } from "../components/ui";
import type { Row } from "../lib/api";
import { useAuth } from "../lib/auth";

const ICONS: Record<string, LucideIcon> = {
  arrivals: LogIn, departures: LogOut, in_house: Users, unconfirmed: CalendarCheck, complaints: MessageSquare,
  service_requests: ClipboardList, occupancy: BedDouble, received_today: Banknote, outstanding: Receipt,
  review_payments: AlertTriangle, housekeeping: Brush, maintenance: Wrench, maintenance_urgent: AlertTriangle,
  orders: UtensilsCrossed, low_stock: ClipboardList, purchases_pending: ClipboardList, leave_pending: Users,
  shifts_pending: Wallet, payroll_pending: Banknote, reviews_pending: Star, hotels: Building2, active: Building2,
  suspended: AlertTriangle, new_hotels: Building2, staff: Users, customers: Users, failed_backups: AlertTriangle,
  last_backup: DatabaseBackup, upcoming: CalendarCheck, unread: MessageSquare,
};
// the figures a manager reads first, shown large; the rest are things waiting to be done
const HEADLINE = ["occupancy", "arrivals", "departures", "in_house", "received_today", "outstanding", "hotels", "active", "new_hotels", "staff", "customers", "last_backup", "upcoming", "unread"];
const MONEY = ["received_today", "outstanding"];
const ALARM = ["review_payments", "maintenance_urgent", "failed_backups", "suspended"];
const PAGES: Row = { reservations: "reservations", reports: "reports", shifts: "shifts" };

function greeting() {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

function Headline({ card, currency, spark, index }: { card: Row; currency?: string; spark?: Row[]; index: number }) {
  const Icon = ICONS[card.key] ?? ClipboardList;
  const share = card.key === "occupancy" ? parseFloat(card.value) : null;
  const body = (
    <>
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-medium text-slate-500">{card.label}</p>
        {card.link
          ? <ArrowUpRight className="size-4 text-slate-300 transition group-hover:text-brand" aria-hidden="true" />
          : <Icon className="size-4 text-slate-300" aria-hidden="true" />}
      </div>
      <div className="mt-3 flex items-end justify-between gap-3">
        <p className="min-w-0 break-words text-2xl font-semibold tracking-tight sm:text-3xl">
          {MONEY.includes(card.key) && currency && <span className="mr-1 text-sm font-medium text-slate-400">{currency}</span>}
          {card.value}
        </p>
        {spark && <Sparkline points={spark as any} />}
      </div>
      {share !== null && (
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-accent/15" aria-hidden="true">
          <div className="h-full rounded-full bg-accent" style={{ width: `${Math.min(share, 100)}%` }} />
        </div>
      )}
    </>
  );
  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: index * 0.03 }}>
      {card.link
        ? <Link className="panel group block h-full p-5 transition hover:-translate-y-0.5 hover:shadow-float" to={`/app/${PAGES[card.link] ?? card.link}`}>{body}</Link>
        : <div className="panel h-full p-5">{body}</div>}
    </motion.div>
  );
}

function Attention({ cards }: { cards: Row[] }) {
  return (
    <section className="panel p-2">
      <h2 className="section-title px-3 pb-2 pt-3">Waiting for attention</h2>
      <ul>
        {cards.map((c) => {
          const Icon = ICONS[c.key] ?? ClipboardList;
          const waiting = Number(c.value) > 0;
          const body = (
            <>
              <span className={`flex size-8 shrink-0 items-center justify-center rounded-lg ${waiting && ALARM.includes(c.key) ? "bg-rose-50 text-rose-600" : waiting ? "bg-amber-50 text-amber-700" : "bg-slate-100 text-slate-400"}`}>
                <Icon className="size-4" aria-hidden="true" />
              </span>
              <span className="min-w-0 flex-1 truncate text-sm text-slate-700">{c.label}</span>
              <span className={`text-sm font-semibold tabular-nums ${waiting ? "" : "text-slate-400"}`}>{c.value}</span>
            </>
          );
          return (
            <li key={c.key}>
              {c.link
                ? <Link className="flex items-center gap-3 rounded-xl px-3 py-2 hover:bg-slate-50" to={`/app/${PAGES[c.link] ?? c.link}`}>{body}</Link>
                : <div className="flex items-center gap-3 px-3 py-2">{body}</div>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Stays({ name, list }: { name: string; list: Row[] }) {
  return (
    <section className="panel overflow-hidden">
      <h2 className="section-title border-b border-line px-5 py-3.5">{label(name)}</h2>
      {list.length ? (
        <ul className="divide-y divide-line">
          {list.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-5 py-3 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{r.guest}</span>
                <span className="block text-xs text-slate-500">{r.reference} · {r.check_in} to {r.check_out}</span>
              </span>
              <Badge value={r.status} />
            </li>
          ))}
        </ul>
      ) : <p className="px-5 py-8 text-center text-sm text-slate-500">None today.</p>}
    </section>
  );
}

function Shortcuts() {
  const { me, can } = useAuth();
  if (!me) return null;
  const links = (me.is_platform_admin
    ? [{ to: "/app/hotels", text: "Hotels", icon: Building2, show: true }, { to: "/app/backups", text: "Backups", icon: DatabaseBackup, show: true }]
    : [
      { to: "/app/reservations?new=1", text: "New reservation", icon: CalendarPlus, show: can("reservations.manage") },
      { to: "/app/rooms", text: "Room board", icon: BedDouble, show: can("rooms.view") },
      { to: "/app/shifts", text: "Cash desk", icon: Wallet, show: can("shifts.manage") },
      { to: "/app/maintenance", text: "Report a fault", icon: Wrench, show: can("maintenance.report", "maintenance.manage") },
      { to: "/app/reports", text: "Reports", icon: FileBarChart, show: can("reports.view_all", "reports.view_branch") },
    ]).filter((l) => l.show);
  return (
    <>
      {links.map(({ to, text, icon: Icon }) => (
        <Link key={to} to={to} className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-300 bg-surface px-3.5 text-sm font-medium text-slate-700 shadow-sm transition first:border-transparent first:bg-brand first:text-white hover:border-slate-400">
          <Icon className="size-4" aria-hidden="true" />{text}
        </Link>
      ))}
    </>
  );
}

export function Dashboard() {
  const { me } = useAuth();
  const { data, error, loading } = useData<Row>("dashboard/");
  if (loading) return <Skeleton />;
  if (!data) return <ErrorNote message={error} />;
  const cards: Row[] = data.cards;
  const headline = cards.filter((c) => HEADLINE.includes(c.key));
  const waiting = cards.filter((c) => !HEADLINE.includes(c.key));
  const date = data.date && new Date(`${data.date}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  const first = (me?.full_name || "").split(" ")[0];
  const lists = Object.entries((data.lists ?? {}) as Record<string, Row[]>);

  return (
    <div className="space-y-6">
      <PageHeader title="Dashboard" description={`${greeting()}${first ? `, ${first}` : ""}.${date ? ` Here is ${date}.` : ""}`}>
        <Shortcuts />
      </PageHeader>
      {!cards.length && <Empty title="No figures for your role yet." />}
      {!!headline.length && (
        <div className="grid grid-cols-1 gap-4 min-[420px]:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6">
          {headline.map((c, i) => <Headline key={c.key} card={c} index={i} currency={data.currency}
            spark={c.key === "received_today" ? data.trends?.money_received : undefined} />)}
        </div>
      )}

      {/* with no charts for this role there is no left column: the waiting list sits on its own */}
      {!data.trends?.bookings && !data.trends?.money_received && !data.room_status ? !!waiting.length && <div className="max-w-xl"><Attention cards={waiting} /></div> : (
        <div className="grid items-start gap-4 xl:grid-cols-3">
          <div className={`space-y-4 ${waiting.length ? "xl:col-span-2" : "xl:col-span-3"}`}>
            {data.trends && (
              <div className="grid gap-4 md:grid-cols-2">
                {data.trends.money_received && <TrendChart title="Money received (net), last 14 days" points={data.trends.money_received} unit={data.currency} />}
                {data.trends.bookings && <TrendChart title="Bookings made, last 14 days" points={data.trends.bookings} />}
              </div>
            )}
            {data.room_status && (
              <section className="panel p-5">
                <div className="mb-4 flex items-center justify-between">
                  <h2 className="section-title">Rooms now</h2>
                  <Link className="link text-sm" to="/app/rooms">Open room board</Link>
                </div>
                <StatusBar counts={data.room_status} />
              </section>
            )}
          </div>
          {!!waiting.length && <Attention cards={waiting} />}
        </div>
      )}

      {!!lists.length && (
        <div className="grid items-start gap-4 lg:grid-cols-2">
          {lists.map(([name, list]) => <Stays key={name} name={name} list={list} />)}
        </div>
      )}
    </div>
  );
}
