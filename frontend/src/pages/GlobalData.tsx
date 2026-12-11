/** Global data management: view, correct, remove and restore a hotel's records, with a reason each time and a full history.
 *  Money records are not here; they are corrected through their own void and reversal screens. */
import { useState } from "react";
import { Button, ErrorNote, Form, Modal, PageHeader, Skeleton, Table, confirmAction, useData, label } from "../components/ui";
import { api, post, type Row } from "../lib/api";

const MONEY_NOTE = "Payments, invoices, folios, refunds and withdrawals are protected: they are never edited or removed here.";

export function GlobalData() {
  const modules = useData<Row[]>("platform/records/modules/");
  const hotels = useData<Row>("tenants/");
  const [module, setModule] = useState("rooms");
  const [tenant, setTenant] = useState("");
  const [removed, setRemoved] = useState(false);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const query = `platform/records/?module=${module}&page=${page}${tenant ? `&tenant=${tenant}` : ""}${removed ? "&removed=1" : ""}${search ? `&search=${encodeURIComponent(search)}` : ""}`;
  const list = useData<Row>(query);
  const [open, setOpen] = useState<{ kind: "edit" | "history" | "reason"; row: Row; action?: string } | null>(null);
  const [detail, setDetail] = useState<Row | null>(null);
  const [error, setError] = useState("");
  const def = (modules.data ?? []).find((m) => m.key === module);
  const close = () => { setOpen(null); setDetail(null); };
  const path = (r: Row) => `platform/records/${r.module}/${r.id}/`;

  const history = async (r: Row) => { setOpen({ kind: "history", row: r }); setDetail(await api(path(r))); };
  const total = list.data?.count ?? 0;
  return (
    <div className="space-y-6">
      <PageHeader title="Global data" description={`Correct, remove or restore records in any hotel. Every change needs a reason and is kept in the record's history. ${MONEY_NOTE}`} />
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm"><span className="mb-1 block font-medium">Module</span>
          <select className="input" value={module} onChange={(e) => { setModule(e.target.value); setPage(1); }}>
            {(modules.data ?? []).map((m) => <option key={m.key} value={m.key}>{m.title}</option>)}
          </select></label>
        <label className="text-sm"><span className="mb-1 block font-medium">Hotel</span>
          <select className="input" value={tenant} onChange={(e) => { setTenant(e.target.value); setPage(1); }}>
            <option value="">All hotels</option>
            {(hotels.data?.results ?? []).map((h: Row) => <option key={h.id} value={h.id}>{h.name}</option>)}
          </select></label>
        <label className="text-sm"><span className="mb-1 block font-medium">Search</span>
          <input className="input" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} placeholder="Name or details" /></label>
        <label className="flex items-center gap-2 pb-3 text-sm"><input type="checkbox" checked={removed} onChange={(e) => { setRemoved(e.target.checked); setPage(1); }} /> Show removed</label>
      </div>
      <ErrorNote message={error || list.error} />
      {!list.data ? <Skeleton /> : (
        <Table search={false} data={list.data.results.map((r: Row) => ({ ...r, details: Object.entries(r.values).filter(([, v]) => v).slice(0, 4).map(([k, v]) => `${label(k)}: ${v}`).join(" · ") }))}
          columns={[{ key: "label", title: "Record" }, { key: "hotel", title: "Hotel" }, { key: "details", title: "Details" }]}
          actions={(r) => (
            <span className="flex flex-wrap gap-1.5">
              {r.is_active && <Button variant="secondary" onClick={() => setOpen({ kind: "edit", row: r })}>Edit</Button>}
              {r.is_active ? <Button variant="secondary" onClick={() => setOpen({ kind: "reason", row: r, action: "remove" })}>Remove</Button>
                : <Button variant="secondary" onClick={() => setOpen({ kind: "reason", row: r, action: "restore" })}>Restore</Button>}
              <Button variant="secondary" onClick={() => history(r)}>History</Button>
            </span>
          )} />
      )}
      <div className="flex items-center justify-between text-sm text-slate-500">
        <span>{total} record(s)</span>
        <span className="flex gap-2">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <Button variant="secondary" disabled={page * 25 >= total} onClick={() => setPage(page + 1)}>Next</Button>
        </span>
      </div>

      <Modal title={open?.kind === "edit" ? `Edit ${open.row.label}` : open?.kind === "history" ? `History of ${open?.row.label}` : `${open?.action === "restore" ? "Restore" : "Remove"} ${open?.row.label ?? ""}`} open={!!open} onClose={close}>
        {open?.kind === "edit" && (
          <Form submit="Save" initial={open.row.values}
            fields={[...(def?.fields ?? []).map((f: string) => ({ name: f })), { name: "reason", required: true, help: "Kept in the history." }]}
            onSubmit={async (v) => { await api(path(open.row), { method: "PATCH", body: v }); close(); list.reload(); }} />
        )}
        {open?.kind === "reason" && (
          <Form submit={open.action === "restore" ? "Restore" : "Remove"} fields={[{ name: "reason", required: true, help: open.action === "remove" ? "The record is switched off and can be restored. Nothing is erased." : "Kept in the history." }]}
            onSubmit={async (v) => {
              if (open.action === "remove" && !(await confirmAction(`Remove ${open.row.label} from ${open.row.hotel}?`, "Remove"))) return;
              await post(`${path(open.row)}${open.action}/`, v); close(); list.reload();
            }} />
        )}
        {open?.kind === "history" && (!detail ? <Skeleton /> : (
          <ul className="space-y-3 text-sm">
            {detail.history.map((h: Row, i: number) => (
              <li key={i} className="rounded-lg border border-line p-3">
                <p className="font-medium capitalize">{h.action} · {new Date(h.at).toLocaleString()} · {h.by}</p>
                <p className="text-slate-600">Reason: {h.reason}</p>
                {h.action === "edit" && Object.keys(h.new).filter((k) => h.new[k] !== h.previous[k]).map((k) => <p key={k}>{label(k)}: {String(h.previous[k] ?? "—")} → {String(h.new[k] ?? "—")}</p>)}
              </li>
            ))}
            {!detail.history.length && <li className="text-slate-500">No changes have been made here.</li>}
          </ul>
        ))}
      </Modal>
    </div>
  );
}
