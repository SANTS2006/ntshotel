import { Plus } from "lucide-react";
import { useState } from "react";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Form, Modal, PageHeader, Pager, Spinner, Table, useData, type Column, type Field } from "./ui";

export type Action = {
  label: string;
  /** appended to `<endpoint><id>/` */
  path: string;
  fields?: Field[];
  initial?: (row: Row) => Row; // what the form starts with
  body?: Row;
  perms?: string[];
  show?: (row: Row) => boolean;
  danger?: boolean;
  method?: "DELETE"; // deletes the row (or `<id>/<path>`)
  download?: (row: Row) => string; // download a file instead of posting
};

export type Resource = {
  slug: string;
  title: string;
  group: string;
  endpoint: string;
  perms: string[]; // any one shows the page
  columns: Column[];
  create?: { fields: Field[]; perms?: string[]; label?: string };
  edit?: { fields: Field[]; perms?: string[]; show?: (row: Row) => boolean };
  actions?: Action[];
};

/** List + create + row actions for one API collection. The server validates and authorises everything. */
export function ResourcePage({ resource }: { resource: Resource }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const { data, error, reload, loading } = useData(`${resource.endpoint}?page=${page}`);
  const [dialog, setDialog] = useState<{ action?: Action; row?: Row; mode: "create" | "edit" | "action" } | null>(null);
  const [failure, setFailure] = useState("");
  const done = () => {
    setDialog(null);
    setFailure("");
    reload();
  };
  const allowed = (perms?: string[]) => !perms || can(...perms);

  const run = async (action: Action, row: Row) => {
    setFailure("");
    try {
      if (action.download) return await download(`${resource.endpoint}${row.id}/${action.path}`, action.download(row));
      if (action.fields) return setDialog({ mode: "action", action, row });
      if (action.danger && !window.confirm(`${action.label}?`)) return;
      const path = `${resource.endpoint}${row.id}/${action.path}`;
      await (action.method ? api(path, { method: action.method }) : post(path, action.body ?? {}));
      done();
    } catch (e: any) {
      setFailure(e.message);
    }
  };

  const rowActions = (row: Row) => (
    <>
      {resource.edit && allowed(resource.edit.perms) && (resource.edit.show?.(row) ?? true) && (
        <Button variant="secondary" onClick={() => setDialog({ mode: "edit", row })}>Edit</Button>
      )}
      {resource.actions?.filter((a) => allowed(a.perms) && (a.show?.(row) ?? true)).map((a) => (
        <Button key={a.label} variant={a.danger ? "danger" : "secondary"} onClick={() => run(a, row)}>{a.label}</Button>
      ))}
    </>
  );

  return (
    <>
      <PageHeader title={resource.title}>
        {resource.create && allowed(resource.create.perms) && (
          <Button onClick={() => setDialog({ mode: "create" })}>
            <Plus className="size-4" /> {resource.create.label ?? "New"}
          </Button>
        )}
      </PageHeader>
      <div className="mb-3"><ErrorNote message={error || failure} /></div>
      {loading ? <Spinner /> : !error && (
        <>
          <Table columns={resource.columns} data={rows(data)}
            actions={resource.edit || resource.actions ? rowActions : undefined} />
          <Pager data={data} page={page} setPage={setPage} />
        </>
      )}
      <Modal open={!!dialog} onClose={() => setDialog(null)}
        title={dialog?.mode === "create" ? `New: ${resource.title}` : dialog?.mode === "edit" ? "Edit" : (dialog?.action?.label ?? "")}>
        {dialog?.mode === "create" && (
          <Form fields={resource.create!.fields} submit="Save"
            onSubmit={(v) => post(resource.endpoint, v).then(done)} />
        )}
        {dialog?.mode === "edit" && (
          <Form fields={resource.edit!.fields} initial={dialog.row} submit="Save changes"
            onSubmit={(v) => api(`${resource.endpoint}${dialog.row!.id}/`, { method: "PATCH", body: v }).then(done)} />
        )}
        {dialog?.mode === "action" && (
          <Form fields={dialog.action!.fields!} submit={dialog.action!.label} initial={dialog.action!.initial?.(dialog.row!)}
            onSubmit={(v) => post(`${resource.endpoint}${dialog.row!.id}/${dialog.action!.path}`, { ...dialog.action!.body, ...v }).then(done)} />
        )}
      </Modal>
    </>
  );
}
