/** Cashier shift, reports and hotel policies. */
import { Download } from "lucide-react";
import { useState } from "react";
import { download, api, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Form, Modal, Notice, PageHeader, Spinner, Table, label, useData } from "../components/ui";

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
      <PageHeader title="Cashier shift">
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
        <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
          {Object.entries(mine.live_totals as Row).map(([k, v]) => (
            <div key={k} className="card"><p className="text-sm text-slate-500">{label(k)}</p><p className="text-xl font-semibold">{String(v)}</p></div>
          ))}
        </div>
      )}
      {loading ? <Spinner /> : (
        <Table data={list} columns={[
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
      <PageHeader title="Reports">
        {name && ["csv", "xlsx", "pdf"].map((fmt) => (
          <Button key={fmt} variant="secondary" onClick={() => save(fmt)}><Download className="size-4" /> {fmt.toUpperCase()}</Button>
        ))}
      </PageHeader>
      <div className="card mb-4 flex flex-wrap items-end gap-3">
        <label className="min-w-56 flex-1 text-sm">Report
          <select className="input" value={name} onChange={(e) => setName(e.target.value)}>
            <option value="">Select…</option>
            {list.data?.map((r) => <option key={r.report} value={r.report}>{r.title}</option>)}
          </select>
        </label>
        {(["start", "end"] as const).map((key) => (
          <label key={key} className="text-sm">{key === "start" ? "From" : "To"}
            <input type="date" className="input" value={range[key]} onChange={(e) => setRange({ ...range, [key]: e.target.value })} />
          </label>
        ))}
      </div>
      <ErrorNote message={list.error || report.error || failure} />
      {report.loading && <Spinner />}
      {name && report.data && (
        <>
          <p className="mb-2 text-sm text-slate-500">{report.data.title} · {report.data.from} to {report.data.to}</p>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            {Object.entries(report.data.summary as Row).filter(([k]) => k !== "note").map(([k, v]) => (
              <div key={k} className="card"><p className="text-sm text-slate-500">{label(k)}</p><p className="text-xl font-semibold">{String(v)}</p></div>
            ))}
          </div>
          {report.data.summary.note && <p className="mb-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900">{report.data.summary.note}</p>}
          <Table data={report.data.rows.map((r: unknown[]) => Object.fromEntries(r.map((v, i) => [String(i), v])))}
            columns={report.data.columns.map((title: string, i: number) => ({ key: String(i), title }))} />
        </>
      )}
    </>
  );
}

export function Policies() {
  const { data, error, reload } = useData<Row>("hotel/policies/");
  const [saved, setSaved] = useState(false);
  if (!data) return error ? <ErrorNote message={error} /> : <Spinner />;
  return (
    <div className="max-w-lg">
      <h2 className="mb-3 font-semibold">Cancellation policy</h2>
      <div className="card space-y-3">
        <p className="text-sm text-slate-600">Fees are a share of the booking total. They apply to confirmed bookings; unpaid online holds cancel free.</p>
        {saved && <Notice>Policy saved.</Notice>}
        <Form submit="Save policy" initial={data} fields={[
          { name: "free_days", type: "number", required: true, label: "Free cancellation until (days before arrival)" },
          { name: "fee_percent", type: "money", required: true, label: "Late cancellation fee (%)" },
          { name: "no_show_fee_percent", type: "money", required: true, label: "No-show fee (%)" },
        ]} onSubmit={(v) => api("hotel/policies/", { method: "PUT", body: v }).then(() => (setSaved(true), reload()))} />
      </div>
    </div>
  );
}
