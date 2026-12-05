/** Cashier shift, reports and hotel policies. */
import { Download } from "lucide-react";
import { useState } from "react";
import { download, api, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, Empty, ErrorNote, Form, Modal, Notice, PageHeader, Skeleton, Spinner, Stat, StatStrip, Table, label, useData } from "../components/ui";

export function Shifts() {
  const { me, can } = useAuth();
  const { data, error, reload, loading } = useData("shifts/");
  const [panel, setPanel] = useState<{ kind: "open" | "expense" | "close"; shift?: Row } | null>(null);
  const [failure, setFailure] = useState("");
  const list = rows(data);
  const mine = list.find((s) => s.status === "open" && s.cashier === me?.email);
  const done = () => (setPanel(null), reload());
  const approve = (shift: Row) => post(`shifts/${shift.id}/approve/`).then(reload).catch((e) => setFailure(e.message));

  return (
    <>
      <PageHeader title="Cashier shift" description="Open the till, record what goes out, count and close.">
        {can("shifts.manage") && !mine && <Button onClick={() => setPanel({ kind: "open" })}>Open shift</Button>}
        {mine && (
          <>
            <Button variant="secondary" onClick={() => setPanel({ kind: "expense", shift: mine })}>Record expense</Button>
            <Button onClick={() => setPanel({ kind: "close", shift: mine })}>Close shift</Button>
          </>
        )}
      </PageHeader>
      <ErrorNote message={error || failure} />
      {mine?.live_totals && (
        <section aria-label="Your open shift" className="mb-5">
          <p className="eyebrow mb-2 flex items-center gap-2"><span className="size-2 animate-pulse rounded-full bg-emerald-500" aria-hidden="true" />Your shift is open</p>
          <StatStrip>
            {Object.entries(mine.live_totals as Row).map(([k, v]) => <Stat key={k} title={label(k)} value={String(v)} />)}
          </StatStrip>
        </section>
      )}
      {loading ? <Skeleton /> : (
        <Table title="Shifts" data={list} columns={[
          { key: "created_at", title: "Opened" }, { key: "cashier" }, { key: "status" }, { key: "opening_balance" }, { key: "expected_balance" },
          { key: "actual_balance" }, { key: "discrepancy" },
        ]} actions={(s) => (can("payments.view_all") && s.status === "closed" ? <Button variant="secondary" onClick={() => approve(s)}>Approve</Button> : null)} />
      )}
      <Modal title={panel ? { open: "Open shift", expense: "Record expense", close: "Close shift" }[panel.kind] : ""} open={!!panel} onClose={() => setPanel(null)}>
        {panel?.kind === "open" && (
          <Form submit="Open" onSubmit={(v) => post("shifts/", v).then(done)} fields={[
            { name: "opening_balance", type: "money", required: true, default: "0" },
            { name: "branch", type: "ref", endpoint: "branches/", help: "Only for hotel-level accounts." },
          ]} />
        )}
        {panel?.kind === "expense" && (
          <Form submit="Record" onSubmit={(v) => post(`shifts/${panel.shift!.id}/movements/`, { ...v, kind: "expense" }).then(done)}
            fields={[{ name: "amount", type: "money", required: true }, { name: "reason", required: true }]} />
        )}
        {panel?.kind === "close" && (
          <Form submit="Close shift" onSubmit={(v) => post(`shifts/${panel.shift!.id}/close/`, v).then(done)}
            fields={[{ name: "actual_balance", type: "money", required: true, label: "Cash counted" }, { name: "notes", type: "textarea" }]} />
        )}
      </Modal>
    </>
  );
}

export function Reports() {
  const list = useData<Row[]>("reports/");
  const [name, setName] = useState("");
  const [range, setRange] = useState({ start: "", end: "" });
  const [failure, setFailure] = useState("");
  const query = new URLSearchParams(Object.entries(range).filter(([, v]) => v)).toString();
  const report = useData<Row>(name ? `reports/${name}/?${query}` : null);
  const save = (fmt: string) =>
    download(`reports/${name}/?${query}${query ? "&" : ""}export=${fmt}`, `${name}.${fmt}`).catch((e) => setFailure(e.message));

  return (
    <>
      <PageHeader title="Reports" description="Pick a report, set the dates, then read it here or download it.">
        {name && ["csv", "xlsx", "pdf"].map((fmt) => (
          <Button key={fmt} variant="secondary" onClick={() => save(fmt)}><Download className="size-4" /> {fmt.toUpperCase()}</Button>
        ))}
      </PageHeader>
      <div className="grid items-start gap-5 lg:grid-cols-[17rem_minmax(0,1fr)]">
        <aside className="panel p-3">
          <label className="block text-sm font-medium lg:hidden">Report
            <select className="input mt-1" value={name} onChange={(e) => setName(e.target.value)}>
              <option value="">Select…</option>
              {list.data?.map((r) => <option key={r.report} value={r.report}>{r.title}</option>)}
            </select>
          </label>
          <nav aria-label="Reports" className="max-h-[70vh] overflow-y-auto max-lg:hidden">
            {list.loading && <Spinner />}
            {list.data?.map((r) => (
              <button key={r.report} type="button" aria-pressed={name === r.report} onClick={() => setName(r.report)}
                className={`block w-full rounded-lg px-3 py-2 text-left text-sm ${name === r.report ? "bg-navy font-medium text-white" : "text-slate-600 hover:bg-slate-100 hover:text-ink"}`}>{r.title}</button>
            ))}
          </nav>
        </aside>
        <div className="min-w-0 space-y-4">
          <div className="panel flex flex-wrap items-end gap-3 p-3">
            {(["start", "end"] as const).map((key) => (
              <label key={key} className="text-xs font-medium text-slate-500">{key === "start" ? "From" : "To"}
                <input type="date" className="input mt-1 !w-44" value={range[key]} onChange={(e) => setRange({ ...range, [key]: e.target.value })} />
              </label>
            ))}
            {report.data && <p className="ml-auto text-sm text-slate-500">{report.data.title} · {report.data.from} to {report.data.to}</p>}
          </div>
          <ErrorNote message={list.error || report.error || failure} />
          {report.loading && <Skeleton />}
          {!name && !list.error && <Empty title="Choose a report to see it." />}
          {name && report.data && (
            <>
              <StatStrip>
                {Object.entries(report.data.summary as Row).filter(([k]) => k !== "note").map(([k, v]) => <Stat key={k} title={label(k)} value={String(v)} />)}
              </StatStrip>
              {report.data.summary.note && <p className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">{report.data.summary.note}</p>}
              <Table data={report.data.rows.map((r: unknown[]) => Object.fromEntries(r.map((v, i) => [String(i), v])))}
                columns={report.data.columns.map((title: string, i: number) => ({ key: String(i), title }))} />
            </>
          )}
        </div>
      </div>
    </>
  );
}

export function Policies() {
  const { data, error, reload } = useData<Row>("hotel/policies/");
  const [saved, setSaved] = useState(false);
  if (!data) return error ? <ErrorNote message={error} /> : <Spinner />;
  return (
    <section className="max-w-2xl">
      <h2 className="section-title mb-3">Cancellation policy</h2>
      <div className="card space-y-4">
        <p className="text-sm text-slate-600">Fees are a share of the booking total. They apply to confirmed bookings; unpaid online holds cancel free.</p>
        {saved && <Notice>Policy saved.</Notice>}
        <Form submit="Save policy" initial={data} fields={[
          { name: "free_days", type: "number", required: true, label: "Free cancellation until (days before arrival)" },
          { name: "fee_percent", type: "money", required: true, label: "Late cancellation fee (%)" },
          { name: "no_show_fee_percent", type: "money", required: true, label: "No-show fee (%)" },
        ]} onSubmit={(v) => api("hotel/policies/", { method: "PUT", body: v }).then(() => (setSaved(true), reload()))} />
      </div>
    </section>
  );
}
