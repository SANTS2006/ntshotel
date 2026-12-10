/** Retire a plan: pick where its hotels go, review every hotel's price, limits and features, then confirm. */
import { useState } from "react";
import { Button, ErrorNote, PageHeader, Table, useData } from "../components/ui";
import { post, rows, type Row } from "../lib/api";

export function PlanMigration() {
  const plans = useData<Row>("platform/plans/?archived=1");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [preview, setPreview] = useState<Row[] | null>(null);
  const [done, setDone] = useState<Row | null>(null);
  const [error, setError] = useState("");
  const list = plans.data ? rows(plans.data) : [];
  const run = async (confirm: boolean) => {
    setError("");
    try {
      const r = await post(`platform/plans/${from}/migrate/`, { to_plan: to, confirm });
      if (confirm) { setDone(r); setPreview(null); } else setPreview(r.preview);
    } catch (e: any) { setError(e.message ?? "Could not do that."); }
  };
  const pick = (value: string, set: (v: string) => void, label: string) => (
    <label className="block text-sm"><span className="mb-1 block font-medium">{label}</span>
      <select className="input" value={value} onChange={(e) => { set(e.target.value); setPreview(null); setDone(null); }}>
        <option value="">Choose a plan</option>
        {list.map((p: Row) => <option key={p.id} value={p.id}>{p.name} ({p.status}, {p.hotels} hotels)</option>)}
      </select></label>
  );
  const blocked = preview?.filter((r) => r.blockers.length).length ?? 0;
  return (
    <div className="space-y-6">
      <PageHeader title="Move hotels between plans" description="Review the effect on every hotel before confirming. Hotels that would exceed the new plan's limits stay where they are. Nothing is ever removed from a hotel." />
      <div className="grid gap-4 sm:grid-cols-2">{pick(from, setFrom, "Move hotels from")}{pick(to, setTo, "Move them to")}</div>
      <Button disabled={!from || !to || from === to} onClick={() => run(false)}>Preview the move</Button>
      <ErrorNote message={error} />
      {preview && (
        <section className="space-y-3">
          <Table data={preview.map((r) => ({ ...r, id: r.tenant, blockers: r.blockers.join("; ") || "None", features_lost: r.features_lost.join(", ") || "None" }))}
            columns={[{ key: "hotel" }, { key: "status" }, { key: "old_price", title: "Pays now" }, { key: "new_price", title: "Would pay" }, { key: "blockers", title: "Blocked by" }, { key: "features_lost", title: "Features lost" }]} />
          <p className="text-sm text-slate-600">{preview.length - blocked} hotel(s) will move; {blocked} will stay because of limits.</p>
          <Button disabled={preview.length === blocked} onClick={() => run(true)}>Confirm: move {preview.length - blocked} hotel(s)</Button>
        </section>
      )}
      {done && <div role="status" className="card !p-4 text-sm">Moved {done.moved} hotel(s). {done.skipped.length} stayed on the old plan because of limits.</div>}
    </div>
  );
}
