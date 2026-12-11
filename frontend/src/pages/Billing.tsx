/** A hotel's own plan, what it has used against the limits, and the invoices addressed to it. */
import { Check, Download, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, Button, ErrorNote, PageHeader, Skeleton, Stat, StatStrip, Table, useData } from "../components/ui";
import { download, post, type Row } from "../lib/api";

/** Monthly or yearly payment for a plan that has both prices. The change starts with the next invoice. */
function CycleChoice({ plan, sub, onDone }: { plan: Row; sub: Row; onDone: () => void }) {
  const [msg, setMsg] = useState("");
  const yearly = sub.billing_interval === "yearly";
  const saving = Number(plan.price) * 12 - Number(plan.annual_price);
  const go = async (cycle: string) => {
    try { await post("hotel/billing/cycle/", { cycle }); setMsg(cycle === "yearly" ? "You will pay once a year from your next invoice." : "You will pay monthly from your next invoice."); onDone(); }
    catch (e: any) { setMsg(e.message ?? "Could not change how you pay."); }
  };
  return (
    <section className="card space-y-2 !p-5 text-sm">
      <h2 className="font-semibold">How you pay</h2>
      <p>{yearly ? `You pay ${plan.currency} ${Number(plan.annual_price).toLocaleString()} once a year.` : `You pay ${plan.currency} ${Number(plan.price).toLocaleString()} each month. Paying yearly costs ${plan.currency} ${Number(plan.annual_price).toLocaleString()}${saving > 0 ? `, which saves ${plan.currency} ${saving.toLocaleString()}` : ""}.`}</p>
      <Button variant="secondary" onClick={() => go(yearly ? "monthly" : "yearly")}>{yearly ? "Pay monthly instead" : "Pay yearly instead"}</Button>
      {msg && <p role="status" className="text-slate-600">{msg}</p>}
    </section>
  );
}

function ChangePlan({ onDone }: { onDone: () => void }) {
  const { data, reload } = useData<Row>("hotel/billing/plans/");
  const [msg, setMsg] = useState("");
  if (!data) return null;
  const go = async (plan: Row) => {
    setMsg("");
    try {
      const r = await post("hotel/billing/plans/", { plan: plan.id, confirm: true });
      setMsg(r.direction !== "upgrade" ? `You will move to ${plan.name} on ${r.takes_effect}.` : r.invoice ? "An invoice for the difference has been added above. The new plan starts when it is paid." : `You are now on ${plan.name}.`);
      reload(); onDone();
    } catch (e: any) { setMsg(e.message ?? "Could not change the plan."); }
  };
  return (
    <section className="space-y-3">
      <h2 className="font-semibold">Change plan</h2>
      {data.scheduled && <p className="text-sm text-slate-600">You are moving to {data.scheduled} when this period ends.</p>}
      <div className="grid gap-4 md:grid-cols-3">
        {(data.plans as Row[]).map((p) => (
          <div key={p.id} className="card flex flex-col gap-2 !p-4 text-sm">
            <p className="font-semibold">{p.name}{p.current && " (yours)"}</p>
            <p>{p.currency} {Number(p.price).toLocaleString()} {p.interval}</p>
            <p className="text-slate-500">{p.max_rooms ?? "Any number of"} rooms · {p.max_branches ?? "any number of"} branches · {p.max_staff ?? "any number of"} staff · {p.max_storage_mb ?? "any amount of"} MB of pictures</p>
            {p.quote?.direction === "upgrade" && <p>Pay {p.currency} {Number(p.quote.amount).toLocaleString()} now for the {p.quote.days_left} days left.</p>}
            {p.quote?.direction !== "upgrade" && p.quote?.direction && <p>{p.quote.blockers?.length ? `Not yet: ${p.quote.blockers.join("; ")}.` : `Starts at renewal on ${p.quote.takes_effect}.`}</p>}
            {p.quote?.unavailable && <p className="text-slate-500">{p.quote.unavailable}</p>}
            {!p.current && p.quote && !p.quote.unavailable && !p.quote.blockers?.length && <Button className="mt-auto" onClick={() => go(p)}>{p.quote.direction === "upgrade" ? "Upgrade" : p.quote.direction === "downgrade" ? "Move down" : "Switch at renewal"}</Button>}
          </div>
        ))}
      </div>
      {msg && <p role="status" className="text-sm">{msg}</p>}
    </section>
  );
}

export function HotelBilling() {
  const { data, error, reload } = useData<Row>("hotel/billing/");
  const [note, setNote] = useState("");
  const pay = async (id: string) => {
    try { window.location.href = (await post(`hotel/billing/invoices/${id}/pay/`)).checkout_url; } catch (e: any) { setNote(e.message ?? "Could not start the payment."); }
  };
  // coming back from the payment page: ask the server, which asks Monime, whether it was paid
  useEffect(() => {
    if (!data || !new URLSearchParams(location.search).has("paid")) return;
    Promise.all((data.invoices as Row[]).filter((i) => i.status === "sent").map((i) => post(`hotel/billing/invoices/${i.id}/verify/`).catch(() => null))).then(reload);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [!!data]);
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
      {data.locked && <div role="alert" className="card !border-rose-300 !bg-rose-50 !p-4 text-sm text-rose-800">Your hotel is paused until your subscription is paid. Pay an invoice below to open it again for your staff and guests.</div>}
      {note && <ErrorNote message={note} />}
      <StatStrip>
        <Stat title="Plan" value={plan.name} hint={`${plan.currency} ${Number(sub.price).toLocaleString()} ${plan.interval}`} />
        <Stat title="Status" value={<Badge value={sub.status} />} hint={sub.cancel_at_period_end ? "Ends at the end of this period" : undefined} />
        <Stat title="Paid up to" value={sub.period_end} hint={sub.trial_ends_at ? `Free trial until ${sub.trial_ends_at}` : undefined} />
        <Stat title="Unpaid" value={`${plan.currency} ${Number(sub.unpaid).toLocaleString()}`} />
      </StatStrip>
      {plan.interval === "monthly" && plan.annual_price != null && sub.price_override == null && <CycleChoice plan={plan} sub={sub} onDone={reload} />}
      <section className="card space-y-4 !p-5">
        <h2 className="font-semibold">Usage against your plan</h2>
        {(["rooms", "branches", "staff", "storage_mb"] as const).map((k) => (
          <div key={k}>
            <div className="mb-1 flex justify-between text-sm"><span className="capitalize">{k === "staff" ? "Staff accounts" : k === "storage_mb" ? "Picture storage (MB)" : k}</span><span>{sub.usage[k]} of {sub.limits[k] ?? "no limit"}</span></div>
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
            { key: "pdf", title: "", render: (r) => <span className="flex gap-2">{r.status === "sent" && data.can_pay_online && <Button onClick={() => pay(r.id)}>Pay now</Button>}<Button variant="secondary" onClick={() => download(`hotel/billing/invoices/${r.id}/pdf/`, `${r.number}.pdf`)}><Download className="size-4" aria-hidden="true" /> PDF</Button></span> }]} />
        {data.pay_to && <p className="text-sm text-slate-500">To pay an invoice, contact {data.pay_to} and quote the invoice number.</p>}
      </section>
      {!data.locked && <ChangePlan onDone={reload} />}
    </div>
  );
}
