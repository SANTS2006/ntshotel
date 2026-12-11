/** One hotel at a glance for the platform: administrators, size, plan, money and recent activity. */
import { Link, useParams } from "react-router-dom";
import { Badge, ErrorNote, PageHeader, Skeleton, Stat, StatStrip, Table, useData } from "../components/ui";
import type { Row } from "../lib/api";

export function HotelOverview() {
  const { id = "" } = useParams();
  const { data, error } = useData<Row>(`tenants/${id}/overview/`);
  if (!data) return error ? <ErrorNote message={error} /> : <Skeleton />;
  const h = data.hotel, s = data.subscription, c = data.counts;
  return (
    <div className="space-y-6">
      <PageHeader title={h.name} description={`${h.city}, ${h.country} · /${h.slug}`}>
        <Link className="link" to="/app/hotels">All hotels</Link>
      </PageHeader>
      <StatStrip>
        <Stat title="Status" value={<Badge value={h.status} />} hint={data.status_reason ? `Reason: ${data.status_reason}` : undefined} />
        <Stat title="Staff · customers" value={`${c.staff} · ${c.customers}`} />
        <Stat title="Branches · rooms" value={`${c.branches} · ${c.rooms}`} />
        <Stat title="Plan" value={s ? s.plan : "None"} hint={s ? `${s.status} · paid to ${s.period_end}` : "Not limited, not billed"} />
      </StatStrip>
      {s && <p className="text-sm text-slate-600">Using {s.usage.rooms}/{s.limits.rooms ?? "∞"} rooms, {s.usage.branches}/{s.limits.branches ?? "∞"} branches and {s.usage.staff}/{s.limits.staff ?? "∞"} staff accounts. Pays {s.currency} {Number(s.price).toLocaleString()}.</p>}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="space-y-2"><h2 className="font-semibold">Administrators</h2><Table search={false} data={data.administrators} columns={[{ key: "full_name", title: "Name" }, { key: "email" }, { key: "is_active", title: "Active" }]} /></section>
        <section className="space-y-2"><h2 className="font-semibold">Platform invoices</h2><Table search={false} data={data.invoices} columns={[{ key: "number" }, { key: "amount" }, { key: "currency" }, { key: "status" }, { key: "due_on" }]} /></section>
        <section className="space-y-2"><h2 className="font-semibold">Status history</h2><Table search={false} data={data.status_history} columns={[{ key: "from" }, { key: "to" }, { key: "reason" }, { key: "at" }]} /></section>
        <section className="space-y-2"><h2 className="font-semibold">Recent activity</h2><Table search={false} data={data.activity} columns={[{ key: "action" }, { key: "created_at", title: "When" }]} /></section>
      </div>
      <section className="card !p-5">
        <h2 className="font-semibold">The hotel's own money</h2>
        <p className="mb-2 text-sm text-slate-500">{data.finance.note}</p>
        <StatStrip><Stat title="Guest payments received" value={Number(data.finance.guest_payments_received).toLocaleString()} /><Stat title="Withdrawn by the hotel" value={Number(data.finance.withdrawn).toLocaleString()} /></StatStrip>
      </section>
    </div>
  );
}
