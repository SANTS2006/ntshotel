import { useState } from "react";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Badge, Button, ErrorNote, Form, Modal, Notice, PageHeader, Spinner, Table, useData } from "../components/ui";

const guestCaption = (g: Row) => `${g.full_name} ${g.phone || g.email || ""}`;
const KEPT = "Bookings, invoices, receipts, payments and the audit log are kept. Backups already made still hold the old details until they expire. This cannot be undone.";

/** For a signed-in customer: download what the hotel holds, or ask for it to be removed. */
export function MyData() {
  const state = useData<Row>("my/data/erasure/");
  const [error, setError] = useState("");

  return (
    <div className="space-y-3">
      <p className="text-sm">Download everything this hotel holds about you, or ask for your personal details to be removed.</p>
      <Button variant="secondary" onClick={() => download("my/data/", "my-data.json").catch((e) => setError(e.message))}>Download my data</Button>
      <ErrorNote message={error || state.error} />
      {state.data?.status === "pending" ? (
        <Notice>Your request to remove your details is waiting for the hotel to act on it.</Notice>
      ) : (
        <>
          {state.data?.status === "refused" && <p className="text-sm text-rose-700">Your last request was refused: {state.data.decision_note}</p>}
          <p className="text-sm text-slate-600">If the hotel approves, your account is closed and your details removed. {KEPT}</p>
          <Form submit="Ask for removal" fields={[{ name: "reason", label: "Reason (optional)" }]}
            onSubmit={async (v) => {
              await post("my/data/erasure/", v);
              state.reload();
            }} />
        </>
      )}
    </div>
  );
}

/** For hotel managers: removal requests, a copy of a guest's data, and what retention would remove. */
export function GuestPrivacy() {
  const { me, can } = useAuth();
  const allowed = can("settings.manage") && !me!.branch;
  const requests = useData(allowed ? "erasure-requests/" : null);
  const retention = useData<Row>(allowed ? "privacy/retention-preview/" : null);
  const [selected, setSelected] = useState<Row | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  if (!allowed) return <p className="text-sm">Only a hotel-wide manager can handle guest data.</p>;
  const done = (text: string) => {
    setSelected(null);
    setMessage(text);
    requests.reload();
    retention.reload();
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Guest privacy" description="Requests to remove details, copies of a guest's data and how long it is kept." />
      {message && <Notice>{message}</Notice>}
      <ErrorNote message={error || requests.error} />

      <section>
        <h2 className="section-title mb-3">Requests to remove details</h2>
        {requests.loading ? <Spinner /> : (
          <Table data={rows(requests.data)} onRow={(r) => r.status === "pending" && setSelected(r)} columns={[
            { key: "guest_name", title: "Guest" }, { key: "reason" }, { key: "decision_note", title: "Note" },
            { key: "status", render: (r) => <Badge value={r.status} /> },
          ]} />
        )}
      </section>

      <div className="grid items-start gap-4 lg:grid-cols-2">
      <section className="card">
        <h2 className="section-title mb-3">A guest asked in person or by phone</h2>
        <Form submit="Record removal request" fields={[
          { name: "guest", type: "ref", endpoint: "guests/", required: true, caption: guestCaption },
          { name: "reason" },
        ]} onSubmit={async (v) => {
          await post("erasure-requests/", v);
          done("Request recorded. Open it above to decide.");
        }} />
      </section>

      <section className="card">
        <h2 className="section-title mb-3">Give a guest a copy of their data</h2>
        <Form submit="Download" fields={[{ name: "guest", type: "ref", endpoint: "guests/", required: true, caption: guestCaption }]}
          onSubmit={(v) => download(`guests/${v.guest}/data/`, "guest-data.json")} />
      </section>
      </div>

      <section className="card space-y-1 text-sm">
        <h2 className="section-title">Retention</h2>
        {retention.data && (retention.data.months
          ? <p>Details of guests with no stay in the last {retention.data.months} months are removed each day. {retention.data.guests} guest(s) would be removed now.</p>
          : <p>Guest details are kept until someone asks. Set a retention period under Settings.</p>)}
        <ErrorNote message={retention.error} />
        <p className="text-slate-500">Check what the law and your accountant require before setting a period.</p>
      </section>

      <Modal title={selected?.guest_name ?? ""} open={!!selected} onClose={() => setSelected(null)}>
        {selected && (
          <div className="space-y-4 text-sm">
            <p>{selected.reason || "No reason given."}</p>
            {selected.blockers.length > 0 ? (
              <ul className="list-disc pl-5 text-rose-700">{selected.blockers.map((b: string) => <li key={b}>{b}</li>)}</ul>
            ) : (
              <>
                <p>{KEPT}</p>
                <Button variant="danger" onClick={() => {
                  setError("");
                  api(`erasure-requests/${selected.id}/approve/`, { method: "POST", body: {} })
                    .then(() => done("Details removed."))
                    .catch((e) => (setSelected(null), setError(e.message)));
                }}>Remove the details</Button>
              </>
            )}
            <Form submit="Refuse" fields={[{ name: "note", label: "Why (sent to the guest)", required: true }]}
              onSubmit={async (v) => {
                await post(`erasure-requests/${selected.id}/refuse/`, v);
                done("Request refused.");
              }} />
          </div>
        )}
      </Modal>
    </div>
  );
}
