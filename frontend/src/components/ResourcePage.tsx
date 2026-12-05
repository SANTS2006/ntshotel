import { Columns3, LayoutGrid, Plus, Rows3 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { VIEWS, type CardView } from "../moduleViews";
import { Badge, Button, Empty, ErrorNote, Form, Menu, Modal, PageHeader, Pager, Skeleton, Table, confirmAction, label, useData, type Column, type Field } from "./ui";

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

function Card({ view, row, actions }: { view: CardView; row: Row; actions: ReactNode }) {
  const image = view.image?.(row);
  const status = view.status?.(row);
  return (
    <article className="panel flex flex-col overflow-hidden transition hover:shadow-float">
      {image && <img src={image} alt="" loading="lazy" className="aspect-[16/9] w-full object-cover" />}
      <div className="flex flex-1 flex-col gap-2 p-4">
        <div className="flex items-start justify-between gap-2">
          <h3 className="font-semibold">{view.title(row)}</h3>
          {status && <Badge value={status} />}
        </div>
        {view.subtitle && <p className="line-clamp-2 text-sm text-slate-500">{view.subtitle(row)}</p>}
        {view.body?.(row)}
        {actions && <div className="mt-auto flex flex-wrap gap-1.5 border-t border-line pt-3">{actions}</div>}
      </div>
    </article>
  );
}

/** Columns by status. Only the loaded page of records is shown, as in the table. */
function Board({ view, columns, by, data, actions }: { view: CardView; columns: string[]; by: string; data: Row[]; actions: (r: Row) => ReactNode }) {
  const present = [...new Set(data.map((r) => String(r[by])))];
  // known steps in their order (when they occur), then anything else the server sent
  const shown = [...columns.filter((c) => present.includes(c)), ...present.filter((c) => !columns.includes(c))];
  return (
    <div className="flex snap-x gap-4 overflow-x-auto pb-2">
      {shown.map((status) => {
        const list = data.filter((r) => String(r[by]) === status);
        return (
          <section key={status} aria-label={label(status)} className="flex w-[17.5rem] shrink-0 snap-start flex-col gap-3 rounded-2xl bg-slate-200/50 p-3">
            <header className="flex items-center justify-between px-1">
              <Badge value={status} />
              <span className="text-xs font-semibold text-slate-500">{list.length}</span>
            </header>
            {list.map((row) => <Card key={row.id} view={view} row={row} actions={actions(row)} />)}
          </section>
        );
      })}
    </div>
  );
}

/** List + create + row actions for one API collection. The server validates and authorises everything. */
export function ResourcePage({ resource, embedded }: { resource: Resource; embedded?: boolean }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const { data, error, reload, loading } = useData(`${resource.endpoint}?page=${page}`);
  const [dialog, setDialog] = useState<{ action?: Action; row?: Row; mode: "create" | "edit" | "action" } | null>(null);
  const [failure, setFailure] = useState("");
  const view = VIEWS[resource.slug];
  const alternative = view?.board ? "board" : view?.cards ? "cards" : null;
  const key = `hh.view.${resource.slug}`;
  const [shape, setShape] = useState(() => {
    try { return localStorage.getItem(key) ?? alternative ?? "table"; } catch { return alternative ?? "table"; }
  });
  const choose = (next: string) => {
    setShape(next);
    try { localStorage.setItem(key, next); } catch { /* private browsing */ }
  };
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
      if (action.danger && !(await confirmAction(`${action.label}?`, action.label))) return;
      const path = `${resource.endpoint}${row.id}/${action.path}`;
      await (action.method ? api(path, { method: action.method }) : post(path, action.body ?? {}));
      done();
    } catch (e: any) {
      setFailure(e.message);
    }
  };

  const rowActions = (row: Row) => {
    const list = [
      ...(resource.edit && allowed(resource.edit.perms) && (resource.edit.show?.(row) ?? true)
        ? [{ key: "edit", text: "Edit", danger: false, go: () => setDialog({ mode: "edit", row }) }] : []),
      ...(resource.actions ?? []).filter((a) => allowed(a.perms) && (a.show?.(row) ?? true))
        .map((a) => ({ key: a.label, text: a.label, danger: !!a.danger, go: () => void run(a, row) })),
    ];
    if (!list.length) return null;
    // two buttons in view, the rest behind a menu
    const front = list.length > 3 ? list.slice(0, 2) : list;
    const button = (a: (typeof list)[number], quiet = false) => (
      <Button key={a.key} size="sm" variant={a.danger ? "danger" : quiet ? "ghost" : "secondary"} onClick={a.go}>{a.text}</Button>
    );
    return (
      <>
        {front.map((a) => button(a))}
        {front.length < list.length && <Menu>{list.slice(front.length).map((a) => button(a, true))}</Menu>}
      </>
    );
  };
  const actions = resource.edit || resource.actions ? rowActions : undefined;
  const records = rows(data);
  const newButton = resource.create && allowed(resource.create.perms) && (
    <Button onClick={() => setDialog({ mode: "create" })}>
      <Plus className="size-4" /> {resource.create.label ?? "New"}
    </Button>
  );
  const toggle = alternative && (
    <div role="group" aria-label="Layout" className="flex rounded-lg border border-line bg-surface p-0.5">
      {[{ value: alternative, text: alternative === "board" ? "Board view" : "Card view", icon: alternative === "board" ? Columns3 : LayoutGrid },
        { value: "table", text: "Table view", icon: Rows3 }].map(({ value, text, icon: Icon }) => (
        <button key={value} type="button" title={text} aria-label={text} aria-pressed={shape === value} onClick={() => choose(value)}
          className={`rounded-md p-2 ${shape === value ? "bg-brand text-white" : "text-slate-500 hover:text-ink"}`}><Icon className="size-4" /></button>
      ))}
    </div>
  );

  return (
    <>
      {embedded ? (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="section-title">{resource.title}</h2>
          <div className="flex gap-2">{toggle}{newButton}</div>
        </div>
      ) : (
        <PageHeader title={resource.title} description={view?.description}>{toggle}{newButton}</PageHeader>
      )}
      {(error || failure) && <div className="mb-4"><ErrorNote message={error || failure} /></div>}
      {loading ? <Skeleton /> : !error && (
        <>
          {shape === "table" || !alternative ? (
            <Table columns={resource.columns} data={records} actions={actions} />
          ) : !records.length ? <Empty /> : shape === "board" ? (
            <Board view={view.cards!} columns={view.board!.columns} by={view.board!.by ?? "status"} data={records} actions={(r) => actions?.(r)} />
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
              {records.map((row) => <Card key={row.id} view={view.cards!} row={row} actions={actions?.(row)} />)}
            </div>
          )}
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
