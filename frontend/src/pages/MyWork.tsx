/** What every staff member can do for themselves: clock in and out, ask for leave, see pay. */
import { useState } from "react";
import { download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { LogIn, LogOut } from "lucide-react";
import { Button, ErrorNote, Form, Modal, Notice, PageHeader, Stat, StatStrip, Table, useData } from "../components/ui";

export function MyWork() {
  const { can } = useAuth();
  const leave = useData<Row[]>("my/leave/");
  const balance = useData<Row[]>("my/leave-balance/");
  const rota = useData<Row[]>("my/rota/");
  const pay = useData<Row>(can("payroll.view_own") ? "my/salary/" : null);
  const reviews = useData<Row[]>("my/performance-reviews/");
  const [asking, setAsking] = useState(false);
  const [acknowledging, setAcknowledging] = useState<Row | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const attempt = (work: () => Promise<unknown>) => {
    setMessage("");
    setError("");
    work().catch((e) => setError(e.message));
  };
  const clock = (direction: "in" | "out") => attempt(async () => {
    const entry = await post(`my/clock-${direction}/`);
    setMessage(`Clocked ${direction} at ${new Date(entry[`clock_${direction}`]).toLocaleTimeString()}.`);
  });
  const structure = pay.data?.structure;

  return (
    <div className="space-y-6">
      <PageHeader title="My work" description="Your hours, shifts, leave and pay.">
        <Button onClick={() => clock("in")}><LogIn className="size-4" aria-hidden="true" /> Clock in</Button>
        <Button variant="secondary" onClick={() => clock("out")}><LogOut className="size-4" aria-hidden="true" /> Clock out</Button>
      </PageHeader>
      {message && <Notice>{message}</Notice>}
      <ErrorNote message={error || leave.error || pay.error} />

      <section>
        <h2 className="section-title mb-3">My shifts</h2>
        <Table data={rows(rota.data)} columns={[{ key: "date" }, { key: "start_time" }, { key: "end_time" }, { key: "hours" }, { key: "note" }]} />
      </section>

      <section>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="section-title">Leave</h2>
          <Button variant="secondary" onClick={() => setAsking(true)}>Request leave</Button>
        </div>
        {!!balance.data?.length && (
          <div className="mb-3">
            <StatStrip>
              {balance.data.map((b) => <Stat key={`${b.kind}${b.year}`} title={`${b.kind === "annual" ? "Annual" : "Sick"} leave ${b.year}`}
                value={b.entitlement ? `${b.remaining} of ${b.entitlement} days left` : `${b.used} days used`} />)}
            </StatStrip>
          </div>
        )}
        <Table data={rows(leave.data)} columns={[{ key: "kind" }, { key: "start_date" }, { key: "end_date" }, { key: "reason" }, { key: "status" }]}
          actions={(r) => r.status === "pending"
            ? <Button variant="secondary" onClick={() => attempt(() => post(`my/leave/${r.id}/cancel/`).then(() => (leave.reload(), balance.reload())))}>Withdraw</Button>
            : null} />
      </section>

      {!!reviews.data?.length && (
        <section>
          <h2 className="section-title mb-3">My reviews</h2>
          <Table data={reviews.data} columns={[{ key: "period_start" }, { key: "period_end" }, { key: "overall" }, { key: "comments" }, { key: "goals" }, { key: "reviewer_name" }, { key: "acknowledged_at" }]}
            actions={(r) => r.acknowledged_at ? null : <Button variant="secondary" onClick={() => setAcknowledging(r)}>Acknowledge</Button>} />
        </section>
      )}

      {pay.data && (
        <section>
          <h2 className="section-title mb-3">Pay</h2>
          {structure && <p className="mb-2 text-sm text-slate-600">Basic salary {structure.basic} from {structure.effective_from}</p>}
          <Table data={pay.data.payslips} columns={[{ key: "year" }, { key: "month" }, { key: "net" }, { key: "currency" }, { key: "paid_at" }]}
            actions={(s) => <Button variant="secondary" onClick={() => attempt(() => download(`my/payslips/${s.id}/pdf/`, `payslip-${s.year}-${s.month}.pdf`))}>PDF</Button>} />
        </section>
      )}

      <Modal title="Acknowledge review" open={!!acknowledging} onClose={() => setAcknowledging(null)}>
        <p className="mb-3 text-sm text-slate-600">This records that you have read it, not that you agree.</p>
        <Form submit="Acknowledge" fields={[{ name: "comment", label: "Your comment", type: "textarea" }]}
          onSubmit={(v) => post(`my/performance-reviews/${acknowledging!.id}/acknowledge/`, v).then(() => (setAcknowledging(null), reviews.reload()))} />
      </Modal>

      <Modal title="Request leave" open={asking} onClose={() => setAsking(false)}>
        <Form submit="Send request" fields={[
          { name: "kind", type: "select", options: ["annual", "sick", "unpaid", "other"], required: true },
          { name: "start_date", type: "date", required: true },
          { name: "end_date", type: "date", required: true },
          { name: "reason", type: "textarea" },
        ]} onSubmit={(v) => post("my/leave/", v).then(() => (setAsking(false), leave.reload(), balance.reload()))} />
      </Modal>
    </div>
  );
}
