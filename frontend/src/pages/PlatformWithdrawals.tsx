/** The platform takes its own subscription revenue out. Never a hotel's money. The server decides every limit. */
import { useState } from "react";
import { download, post, rows, type Row } from "../lib/api";
import { Button, ErrorNote, Form, Notice, PageHeader, Skeleton, Stat, StatStrip, Table, confirmAction, useData } from "../components/ui";

const PROVIDERS = [{ value: "m17", label: "Orange Money" }, { value: "m18", label: "Other mobile money (m18)" }];

export function PlatformWithdrawals() {
  const summary = useData<Row>("platform/withdrawals/summary/");
  const history = useData("platform/withdrawals/");
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const reload = () => (summary.reload(), history.reload());

  if (!summary.data) return summary.error ? <ErrorNote message={summary.error} /> : <Skeleton />;
  const s = summary.data;
  const figures = [["Subscription payments received", s.received], ["Already withdrawn", s.withdrawn], ["Being sent", s.pending], ["Available to withdraw", s.available]];

  const check = (row: Row) => {
    setError("");
    post(`platform/withdrawals/${row.id}/sync/`).then(reload).catch((e) => setError(e.message));
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Platform revenue withdrawals" description="Send the subscription revenue hotels have paid the platform to mobile money. Hotels' own money is never here." />
      {!s.enabled ? <Notice>{s.reason}</Notice> : (
        <>
          <StatStrip>
            {figures.map(([title, value]) => <Stat key={title} strong={title === "Available to withdraw"} title={title} value={`${s.currency} ${value}`} />)}
          </StatStrip>
          <p className="text-sm text-slate-500">These figures come from this system's records of confirmed subscription payments.</p>
          <section className="card max-w-xl">
            <h2 className="section-title mb-4">Send to mobile money</h2>
            {message && <Notice>{message}</Notice>}
            <Form key={key} submit="Withdraw" fields={[
              { name: "amount", type: "money", required: true },
              { name: "provider_id", type: "select", label: "Mobile money", options: PROVIDERS, required: true },
              { name: "phone", required: true, help: "Choose +232, then the 8 digits. Check it carefully: it cannot be undone." },
              { name: "password", type: "password", required: true, label: "Your password" },
              ...(s.two_step ? [{ name: "otp", required: true, label: "Code from your authenticator app" }] : []),
            ]} onSubmit={async (v) => {
              setMessage("");
              if (!(await confirmAction(`Send ${s.currency} ${v.amount} to ${v.phone}? This cannot be undone.`, "Send money"))) return;
              const made = await post("platform/withdrawals/", { ...v, idempotency_key: key });
              setMessage(made.status === "failed" ? `${made.number} failed. The money was not sent.`
                : made.status === "completed" ? `${made.number} was sent.`
                : `${made.number} is being sent. Check it below.`);
              setKey(crypto.randomUUID());
              reload();
            }} />
          </section>
        </>
      )}
      <section>
        <div className="mb-3 flex items-center justify-between"><h2 className="section-title">History</h2>
          <Button variant="secondary" onClick={() => download("platform/withdrawals/export/", "platform-withdrawals.csv")}>Export CSV</Button></div>
        <ErrorNote message={error || history.error} />
        <Table data={rows(history.data)} columns={[
          { key: "number" }, { key: "amount" }, { key: "phone" }, { key: "status" }, { key: "requested_by", title: "By" },
          { key: "failure_code", title: "Problem" }, { key: "created_at", title: "Date" },
        ]} actions={(r) => ["sending", "processing"].includes(r.status)
          ? <Button variant="secondary" onClick={() => check(r)}>Check status</Button> : null} />
      </section>
    </div>
  );
}
