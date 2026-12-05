import { useState } from "react";
import { rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ErrorNote, Modal, PageHeader, Pager, Skeleton, Table, useData } from "../components/ui";

const FILTERS = [
  { name: "action", label: "Action contains", type: "text" },
  { name: "user", label: "User email contains", type: "text" },
  { name: "from", label: "From", type: "date" },
  { name: "to", label: "To", type: "date" },
];

const words = (action: string) => action.replaceAll("_", " ").replaceAll(".", ": ");

function Values({ title, values }: { title: string; values: Row | null }) {
  if (!values) return null;
  return (
    <div>
      <h3 className="font-semibold">{title}</h3>
      <dl className="grid grid-cols-[9rem_1fr] gap-x-2">
        {Object.entries(values).map(([key, value]) => (
          <div key={key} className="contents">
            <dt className="text-slate-500">{key.replaceAll("_", " ")}</dt>
            <dd className="break-all">{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** Who did what, and when. Read only. */
export function AuditLog() {
  const { me, can } = useAuth();
  const platform = !!me!.is_platform_admin;
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Row | null>(null);
  const query = new URLSearchParams({ page: String(page), ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) });
  const { data, error, loading } = useData(platform || can("audit.view") ? `audit-logs/?${query}` : null);

  if (!platform && !can("audit.view")) return <p className="text-sm">You may not read the audit log.</p>;
  return (
    <>
      <PageHeader title="Audit log" description="Who did what, and when. Nothing here can be edited." />
      <div className="panel mb-4 grid gap-3 p-3 sm:grid-cols-2 lg:grid-cols-4">
        {FILTERS.map((f) => (
          <label key={f.name} className="text-xs font-medium text-slate-500">
            {f.label}
            <input className="input mt-1" type={f.type} placeholder={`Enter your ${f.name.replaceAll("_", " ")}`} value={filters[f.name] ?? ""}
              onChange={(e) => (setFilters({ ...filters, [f.name]: e.target.value }), setPage(1))} />
          </label>
        ))}
      </div>
      <ErrorNote message={error} />
      {loading ? <Skeleton /> : (
        <>
          <Table search={false} data={rows(data)} onRow={setSelected} columns={[
            { key: "created_at", title: "When" },
            { key: "action", render: (r) => words(r.action) },
            { key: "user" },
            ...(platform ? [{ key: "hotel" }] : [{ key: "branch" }]),
            { key: "resource_type", title: "On" },
          ]} />
          <Pager data={data} page={page} setPage={setPage} />
        </>
      )}
      <Modal side title={selected ? words(selected.action) : ""} open={!!selected} onClose={() => setSelected(null)}>
        {selected && (
          <div className="space-y-3 text-sm">
            <p>{new Date(selected.created_at).toLocaleString()} · {selected.user ?? "No signed-in user"}{selected.ip_address && ` · from ${selected.ip_address}`}</p>
            {selected.resource_type && <p className="break-all text-slate-500">{selected.resource_type} {selected.resource_id}</p>}
            <Values title="Before" values={selected.previous_values} />
            <Values title="After" values={selected.new_values} />
          </div>
        )}
      </Modal>
    </>
  );
}
