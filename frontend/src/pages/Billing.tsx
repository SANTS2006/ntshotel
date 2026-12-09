/** A hotel's own plan, what it has used against the limits, and the invoices addressed to it. */
import { Check, Download, X } from "lucide-react";
import { Badge, Button, ErrorNote, PageHeader, Skeleton, Stat, StatStrip, Table, useData } from "../components/ui";
import { download, type Row } from "../lib/api";

export function HotelBilling() {
  const { data, error } = useData<Row>("hotel/billing/");
  if (!data) return error ? <ErrorNote message={error} /> : <Skeleton />;
  const { plan, subscription: sub, features, invoices } = data;
  if (!plan) return (
    <div className="space-y-6">
      <PageHeader title="Plan and billing" description="Your plan with the platform and your invoices." />
      <div className="card !p-6 text-slate-600">No plan has been set up for this hotel yet, so nothing is limited and nothing is billed. The platform will contact you when one is.</div>
    </div>
  );
  const bar = (used: number, cap: number | null) => (cap == null ? 0 : Math.min(100, (used / cap) * 100));
  return (
    <div className="space-y-6">
      <PageHeader title="Plan and billing" description="Your plan with the platform, what it includes and your invoices." />
      <StatStrip>
        <Stat title="Plan" value={plan.name} hint={`${plan.currency} ${Number(sub.price).toLocaleString()} ${plan.interval}`} />
        <Stat title="Status" value={<Badge value={sub.status} />} hint={sub.cancel_at_period_end ? "Ends at the end of this period" : undefined} />
        <Stat title="Paid up to" value={sub.period_end} hint={sub.trial_ends_at ? `Free trial until ${sub.trial_ends_at}` : undefined} />
        <Stat title="Unpaid" value={`${plan.currency} ${Number(sub.unpaid).toLocaleString()}`} />
      </StatStrip>
      <section className="card space-y-4 !p-5">
        <h2 className="font-semibold">Usage against your plan</h2>
        {(["rooms", "branches", "staff"] as const).map((k) => (
          <div key={k}>
            <div className="mb-1 flex justify-between text-sm"><span className="capitalize">{k === "staff" ? "Staff accounts" : k}</span><span>{sub.usage[k]} of {sub.limits[k] ?? "no limit"}</span></div>
            <div className="h-2 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-label={k} aria-valuenow={sub.usage[k]} aria-valuemax={sub.limits[k] ?? undefined}>
              <div className="h-full rounded-full bg-[var(--brand)]" style={{ width: `${bar(sub.usage[k], sub.limits[k])}%` }} />
            </div>
          </div>
        ))}
        <ul className="grid gap-2 pt-2 text-sm sm:grid-cols-2">
          {Object.entries(features as Row).map(([code, x]: [string, any]) => (
            <li key={code} className={`flex items-center gap-2 ${x.included ? "" : "text-slate-400"}`}>
              {x.included ? <Check className="size-4 text-emerald-600" aria-hidden="true" /> : <X className="size-4" aria-hidden="true" />}{x.label}{!x.included && " (not in your plan)"}
            </li>
          ))}
        </ul>
      </section>
      <section className="space-y-3">
        <h2 className="font-semibold">Invoices</h2>
        <Table data={invoices}
          columns={[{ key: "number" }, { key: "description" }, { key: "amount", render: (r) => `${r.currency} ${Number(r.amount).toLocaleString()}` }, { key: "status" }, { key: "due_on" },
            { key: "pdf", title: "", render: (r) => <Button variant="secondary" onClick={() => download(`hotel/billing/invoices/${r.id}/pdf/`, `${r.number}.pdf`)}><Download className="size-4" aria-hidden="true" /> PDF</Button> }]} />
        {data.pay_to && <p className="text-sm text-slate-500">To pay an invoice, contact {data.pay_to} and quote the invoice number.</p>}
      </section>
    </div>
  );
}
