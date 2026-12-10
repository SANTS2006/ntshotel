/** Platform analytics: hotels, subscriptions and the platform's own subscription revenue, from stored records. */
import { useState } from "react";
import { ErrorNote, PageHeader, Skeleton, Stat, StatStrip, Table, useData } from "../components/ui";
import type { Row } from "../lib/api";

const RANGES: [string, string][] = [["today", "Today"], ["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["year", "This year"], ["custom", "Custom"]];
const money = (v: any) => Number(v ?? 0).toLocaleString(undefined, { maximumFractionDigits: 2 });

/** A line over time with the filled area under it; the figures are in the table view and the hover titles. */
function Line({ points, label }: { points: { date: string; value: number }[]; label: string }) {
  const w = 600, h = 140, max = Math.max(1, ...points.map((p) => p.value));
  const x = (i: number) => (points.length < 2 ? w / 2 : (i / (points.length - 1)) * w);
  const y = (v: number) => h - 8 - (v / max) * (h - 20);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.value)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={label} className="h-40 w-full">
      <path d={`${path} L${x(points.length - 1)},${h} L0,${h} Z`} fill="var(--brand)" opacity="0.15" />
      <path d={path} fill="none" stroke="var(--brand)" strokeWidth="2" />
      {points.map((p, i) => <circle key={p.date} cx={x(i)} cy={y(p.value)} r="6" fill="transparent"><title>{`${p.date}: ${money(p.value)}`}</title></circle>)}
    </svg>
  );
}

function Bars({ rows, label }: { rows: { name: string; value: number }[]; label: string }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul aria-label={label} className="space-y-2">
      {rows.map((r) => (
        <li key={r.name} className="text-sm">
          <div className="flex justify-between"><span>{r.name}</span><span className="font-medium">{money(r.value)}</span></div>
          <div className="mt-1 h-2 rounded-full bg-slate-200"><div className="h-full rounded-full bg-[var(--brand)]" style={{ width: `${(r.value / max) * 100}%` }} /></div>
        </li>
      ))}
      {!rows.length && <li className="text-sm text-slate-500">Nothing yet.</li>}
    </ul>
  );
}

export function Analytics() {
  const [range, setRange] = useState("30d");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const query = range === "custom" ? (from && to ? `?range=custom&from=${from}&to=${to}` : "?range=30d") : `?range=${range}`;
  const { data, error } = useData<Row>(`platform/analytics/${query}`);
  if (!data) return error ? <ErrorNote message={error} /> : <Skeleton />;
  const k = data.kpis;
  const pct = (v: number | null) => (v == null ? "No data yet" : `${v}%`);
  return (
    <div className="space-y-6">
      <PageHeader title="Analytics" description="Hotels, subscriptions and the platform's own subscription revenue. Hotels' guest payments are shown apart and are not platform revenue." />
      <div className="flex flex-wrap items-end gap-2">
        {RANGES.map(([key, name]) => (
          <button key={key} type="button" onClick={() => setRange(key)} aria-pressed={range === key}
            className={`rounded-lg border px-3 py-1.5 text-sm ${range === key ? "border-[var(--brand)] bg-[var(--brand)] text-white" : "border-line"}`}>{name}</button>
        ))}
        {range === "custom" && (
          <>
            <input aria-label="From" type="date" className="input !w-auto" value={from} onChange={(e) => setFrom(e.target.value)} />
            <input aria-label="To" type="date" className="input !w-auto" value={to} onChange={(e) => setTo(e.target.value)} />
          </>
        )}
      </div>
      <StatStrip>
        <Stat title="Hotels" value={k.hotels} hint={`${k.active_hotels} active · ${k.suspended_hotels} suspended · ${k.deleted_hotels} deleted`} />
        <Stat title="On trial" value={k.on_trial} hint={`Trial conversion ${pct(k.trial_conversion_rate)}`} />
        <Stat title="Paying" value={k.active_subscriptions} hint={`${k.past_due} past due · ${k.expired} expired`} />
        <Stat title="People · branches" value={`${k.users} · ${k.branches}`} />
      </StatStrip>
      <StatStrip>
        <Stat title="Revenue in period" value={money(k.revenue_in_range)} hint={`All time ${money(k.revenue_total)}`} />
        <Stat title="Monthly recurring" value={money(k.mrr)} hint={`Yearly ${money(k.arr)}`} />
        <Stat title="Payments" value={`${k.payments_succeeded} paid`} hint={`${k.payments_failed} failed · ${k.payments_pending} pending · success ${pct(k.payment_success_rate)}`} />
        <Stat title="Plan changes · cancelled" value={`${k.upgrades_or_changes} · ${k.cancellations}`} />
      </StatStrip>
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="card !p-5"><h2 className="mb-2 font-semibold">Subscription revenue</h2><Line points={data.revenue_series} label="Subscription revenue per day" /></section>
        <section className="card !p-5"><h2 className="mb-2 font-semibold">New subscriptions</h2><Line points={data.growth_series} label="New subscriptions per day" /></section>
        <section className="card !p-5"><h2 className="mb-3 font-semibold">Subscribers by plan</h2>
          <Bars label="Subscribers by plan" rows={data.by_plan.map((p: Row) => ({ name: p.plan, value: p.subscribers }))} /></section>
        <section className="card !p-5"><h2 className="mb-3 font-semibold">Revenue by plan</h2>
          <Bars label="Revenue by plan" rows={data.by_plan.map((p: Row) => ({ name: p.plan, value: Number(p.revenue) }))} /></section>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="space-y-2"><h2 className="font-semibold">Near their plan limits</h2><Table data={data.near_limits} columns={[{ key: "hotel" }, { key: "limit" }, { key: "used" }, { key: "allowed" }]} /></section>
        <section className="space-y-2"><h2 className="font-semibold">Renewals in the next 14 days</h2><Table data={data.renewals} columns={[{ key: "hotel" }, { key: "plan" }, { key: "date" }, { key: "status" }]} /></section>
        <section className="space-y-2"><h2 className="font-semibold">Unpaid or locked</h2><Table data={data.overdue} columns={[{ key: "hotel" }, { key: "plan" }, { key: "status" }]} /></section>
        <section className="space-y-2"><h2 className="font-semibold">Recently joined</h2><Table data={data.recent_hotels} columns={[{ key: "name" }, { key: "city" }, { key: "status" }, { key: "created_at" }]} /></section>
      </div>
      <section className="card !p-5">
        <h2 className="font-semibold">The hotels' own business</h2>
        <p className="mb-3 text-sm text-slate-500">{data.hotels_business.note}</p>
        <StatStrip>
          <Stat title="Bookings" value={data.hotels_business.bookings} /><Stat title="Guests" value={data.hotels_business.guests} />
          <Stat title="Rooms" value={data.hotels_business.rooms} /><Stat title="Guest payments received" value={money(data.hotels_business.guest_payments_received)} />
        </StatStrip>
      </section>
    </div>
  );
}
