import { AnimatePresence, motion } from "framer-motion";
import { Loader2, X } from "lucide-react";
import { useCallback, useEffect, useState, type ButtonHTMLAttributes, type FormEvent, type ReactNode } from "react";
import { api, rows, type Row } from "../lib/api";

export const label = (value: string) => value.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export function useData<T = any>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  useEffect(() => {
    if (!path) {
      setData(null);
      setError("");
      return;
    }
    let live = true;
    setError("");
    api<T>(path)
      .then((d) => live && setData(d))
      .catch((e) => live && (setData(null), setError(e.message)));
    return () => {
      live = false;
    };
  }, [path, version]);
  return { data, error, reload, loading: !!path && data === null && !error };
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger"; busy?: boolean };

export function Button({ variant = "primary", busy, className = "", children, ...props }: ButtonProps) {
  const styles = {
    primary: "bg-brand text-white hover:opacity-90",
    secondary: "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
    danger: "bg-rose-600 text-white hover:bg-rose-700",
  }[variant];
  return (
    <button
      type="button"
      {...props}
      disabled={busy || props.disabled}
      className={`inline-flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition disabled:opacity-50 ${styles} ${className}`}
    >
      {busy && <Loader2 className="size-4 animate-spin" />}
      {children}
    </button>
  );
}

export const ErrorNote = ({ message }: { message?: string }) =>
  message ? <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">{message}</p> : null;

export const Notice = ({ children }: { children: ReactNode }) => (
  <p role="status" className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{children}</p>
);

export const Spinner = () => <Loader2 aria-label="Loading" className="mx-auto my-8 size-6 animate-spin text-slate-400" />;

const TONES: Record<string, string> = {
  confirmed: "bg-emerald-100 text-emerald-800", available: "bg-emerald-100 text-emerald-800",
  active: "bg-emerald-100 text-emerald-800", completed: "bg-emerald-100 text-emerald-800",
  checked_in: "bg-sky-100 text-sky-800", occupied: "bg-sky-100 text-sky-800", open: "bg-sky-100 text-sky-800",
  cancelled: "bg-rose-100 text-rose-800", rejected: "bg-rose-100 text-rose-800", suspended: "bg-rose-100 text-rose-800",
  dirty: "bg-amber-100 text-amber-800", pending: "bg-amber-100 text-amber-800", partially_paid: "bg-amber-100 text-amber-800",
  awaiting_payment: "bg-amber-100 text-amber-800", urgent: "bg-rose-100 text-rose-800",
};

export const Badge = ({ value }: { value: string }) => (
  <span className={`inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${TONES[value] ?? "bg-slate-100 text-slate-700"}`}>
    {label(value)}
  </span>
);

export type Column = { key: string; title?: string; render?: (row: Row) => ReactNode };

export function Table({ columns, data, onRow, actions }: {
  columns: Column[];
  data: Row[];
  onRow?: (row: Row) => void;
  actions?: (row: Row) => ReactNode;
}) {
  if (!data.length) return <p className="card text-center text-sm text-slate-500">Nothing here yet.</p>;
  const cell = (c: Column, row: Row) => {
    if (c.render) return c.render(row);
    const v = row[c.key];
    if (v === null || v === undefined || v === "") return "—";
    if (typeof v === "boolean") return v ? "Yes" : "No";
    if (c.key === "status" || c.key === "priority") return <Badge value={String(v)} />;
    if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T/.test(v)) return new Date(v).toLocaleString();
    return String(v);
  };
  return (
    <div className="card overflow-x-auto p-0">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
          <tr>
            {columns.map((c) => <th key={c.key} className="px-4 py-2 font-medium">{c.title ?? label(c.key)}</th>)}
            {actions && <th className="px-4 py-2"><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.map((row, i) => (
            <tr key={row.id ?? i} className={onRow ? "cursor-pointer hover:bg-slate-50" : ""} onClick={() => onRow?.(row)}>
              {columns.map((c) => <td key={c.key} className="px-4 py-2 align-top">{cell(c, row)}</td>)}
              {actions && (
                <td className="px-4 py-2" onClick={(e) => e.stopPropagation()}>
                  <div className="flex flex-wrap justify-end gap-1">{actions(row)}</div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Modal({ title, open, onClose, children }: { title: string; open: boolean; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-slate-900/40 p-4"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={onClose}>
          <motion.div role="dialog" aria-modal="true" aria-label={title} onMouseDown={(e) => e.stopPropagation()}
            className="my-8 w-full max-w-xl rounded-xl bg-white p-5 shadow-xl" initial={{ y: 16 }} animate={{ y: 0 }}>
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-lg font-semibold">{title}</h2>
              <button type="button" aria-label="Close" onClick={onClose}><X className="size-5 text-slate-500" /></button>
            </div>
            {children}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

// ------------------------------------------------------------------ forms

export type Field = {
  name: string;
  label?: string;
  type?: "text" | "email" | "password" | "number" | "money" | "date" | "time" | "textarea" | "select" | "checkbox" | "ref" | "multiref" | "weekdays" | "lines" | "file" | "checks";
  options?: (string | { value: string; label: string })[];
  /** for ref/multiref: list endpoint and how to caption each row */
  endpoint?: string;
  caption?: (row: Row) => string;
  valueKey?: string;
  fields?: Field[]; // for lines
  required?: boolean;
  default?: unknown;
  help?: string;
};

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function RefSelect({ field, value, onChange }: { field: Field; value: any; onChange: (v: any) => void }) {
  const { data, error } = useData(`${field.endpoint}${field.endpoint!.includes("?") ? "&" : "?"}page_size=100`);
  const options = rows(data);
  const multiple = field.type === "multiref";
  return (
    <>
      <select className="input" multiple={multiple} required={field.required} value={value ?? (multiple ? [] : "")}
        onChange={(e) => onChange(multiple ? Array.from(e.target.selectedOptions, (o) => o.value) : e.target.value)}>
        {!multiple && <option value="">Select…</option>}
        {options.map((row) => {
          const v = row[field.valueKey ?? "id"];
          return <option key={v} value={v}>{field.caption?.(row) ?? row.name ?? row.full_name ?? v}</option>;
        })}
      </select>
      <ErrorNote message={error} />
    </>
  );
}

/** A set of tick boxes; the choices come from `options` or from an endpoint returning strings. */
function Checks({ field, value, onChange }: { field: Field; value: any; onChange: (v: any) => void }) {
  const { data, error } = useData<string[]>(field.endpoint ?? null);
  const chosen: string[] = value ?? [];
  const options = (field.options as string[] | undefined) ?? data ?? [];
  return (
    <div className="grid max-h-56 grid-cols-2 gap-1 overflow-y-auto rounded-lg border border-slate-200 p-2 text-sm">
      {options.map((option) => (
        <label key={option} className="flex items-center gap-2">
          <input type="checkbox" checked={chosen.includes(option)}
            onChange={(e) => onChange(e.target.checked ? [...chosen, option] : chosen.filter((c) => c !== option))} />
          {label(option.replace(".", ": "))}
        </label>
      ))}
      <ErrorNote message={error} />
    </div>
  );
}

function Control({ field, value, onChange }: { field: Field; value: any; onChange: (v: any) => void }) {
  const type = field.type ?? "text";
  if (type === "checks") return <Checks field={field} value={value} onChange={onChange} />;
  if (type === "file")
    return <input className="input" type="file" accept="image/jpeg,image/png,image/webp" required={field.required}
      onChange={(e) => onChange(e.target.files?.[0])} />;
  if (type === "ref" || type === "multiref") return <RefSelect field={field} value={value} onChange={onChange} />;
  if (type === "select")
    return (
      <select className="input" required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Select…</option>
        {field.options!.map((o) => {
          const option = typeof o === "string" ? { value: o, label: label(o) } : o;
          return <option key={option.value} value={option.value}>{option.label}</option>;
        })}
      </select>
    );
  if (type === "textarea")
    return <textarea className="input" rows={3} required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  if (type === "checkbox")
    return <input type="checkbox" className="size-4 accent-(--brand)" checked={!!value} onChange={(e) => onChange(e.target.checked)} />;
  if (type === "weekdays")
    return (
      <div className="flex flex-wrap gap-3 text-sm">
        {WEEKDAYS.map((day, i) => (
          <label key={day} className="flex items-center gap-1">
            <input type="checkbox" checked={(value ?? []).includes(i)}
              onChange={(e) => onChange(e.target.checked ? [...(value ?? []), i] : value.filter((d: number) => d !== i))} />
            {day}
          </label>
        ))}
      </div>
    );
  if (type === "lines") {
    const lines: Row[] = value ?? [{}];
    return (
      <div className="space-y-2">
        {lines.map((line, i) => (
          <div key={i} className="flex flex-wrap items-end gap-2 rounded-lg bg-slate-50 p-2">
            {field.fields!.map((sub) => (
              <div key={sub.name} className="min-w-32 flex-1">
                <span className="text-xs text-slate-500">{sub.label ?? label(sub.name)}</span>
                <Control field={sub} value={line[sub.name]}
                  onChange={(v) => onChange(lines.map((l, j) => (j === i ? { ...l, [sub.name]: v } : l)))} />
              </div>
            ))}
            {lines.length > 1 && <Button variant="secondary" onClick={() => onChange(lines.filter((_, j) => j !== i))}>Remove</Button>}
          </div>
        ))}
        <Button variant="secondary" onClick={() => onChange([...lines, {}])}>Add line</Button>
      </div>
    );
  }
  return (
    <input className="input" type={type === "money" ? "number" : type} step={type === "money" ? "0.01" : undefined}
      required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
  );
}

/** Drops empty optional values so the server applies its own defaults, but keeps a text box the user emptied. */
export function clean(values: Row, fields: Field[], initial: Row = {}): Row {
  const out: Row = {};
  for (const f of fields) {
    let v = values[f.name];
    if (f.type === "lines") v = (v ?? []).map((line: Row) => clean(line, f.fields!)).filter((l: Row) => Object.keys(l).length);
    // a file field holding a string is the current picture's address, not a new upload
    if (f.type === "file" && !(v instanceof File)) continue;
    const emptied = v === "" && !!initial[f.name] && ["text", "textarea", "email", undefined].includes(f.type);
    if (v !== undefined && (v !== "" || emptied)) out[f.name] = v;
  }
  return out;
}

export function Form({ fields, initial, submit, onSubmit }: {
  fields: Field[];
  initial?: Row;
  submit: string;
  onSubmit: (values: Row) => Promise<unknown>;
}) {
  const [values, setValues] = useState<Row>(() => ({
    ...Object.fromEntries(fields.filter((f) => f.default !== undefined).map((f) => [f.name, f.default])),
    ...initial,
  }));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onSubmit(clean(values, fields, initial));
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={send} className="space-y-3">
      {fields.map((f) => {
        const Wrap = f.type === "lines" || f.type === "weekdays" || f.type === "checks" ? "div" : "label";
        return (
          <Wrap key={f.name} className="block">
            <span className="mb-1 block text-sm font-medium text-slate-700">{f.label ?? label(f.name)}{f.required && " *"}</span>
            <Control field={f} value={values[f.name]} onChange={(v) => setValues((s) => ({ ...s, [f.name]: v }))} />
            {f.help && <span className="mt-1 block text-xs text-slate-500">{f.help}</span>}
          </Wrap>
        );
      })}
      <ErrorNote message={error} />
      <Button type="submit" busy={busy}>{submit}</Button>
    </form>
  );
}

export const PageHeader = ({ title, children }: { title: string; children?: ReactNode }) => (
  <header className="mb-4 flex flex-wrap items-center justify-between gap-3">
    <h1 className="text-2xl font-semibold">{title}</h1>
    <div className="flex flex-wrap gap-2">{children}</div>
  </header>
);

export function Pager({ data, page, setPage }: { data: any; page: number; setPage: (n: number) => void }) {
  if (!data || Array.isArray(data) || (!data.next && !data.previous)) return null;
  return (
    <div className="mt-3 flex items-center justify-end gap-2 text-sm text-slate-600">
      <span>{data.count} records · page {page}</span>
      <Button variant="secondary" disabled={!data.previous} onClick={() => setPage(page - 1)}>Previous</Button>
      <Button variant="secondary" disabled={!data.next} onClick={() => setPage(page + 1)}>Next</Button>
    </div>
  );
}
