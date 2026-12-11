import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, ArrowDown, ArrowUp, CheckCircle2, ChevronLeft, ChevronRight, Eye, EyeOff, Inbox, MoreHorizontal, Search, X } from "lucide-react";
import { createPortal } from "react-dom";
import { PhoneInput } from "./PhoneInput";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ButtonHTMLAttributes, type FormEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { api, rows, type Row } from "../lib/api";
import { Loader, LogoMark } from "./Loader";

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

// ------------------------------------------------------------------ buttons and messages
type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "ghost"; size?: "sm" | "md" | "lg"; busy?: boolean;
};

export const buttonClass = (variant: NonNullable<ButtonProps["variant"]> = "primary", size: NonNullable<ButtonProps["size"]> = "md") => {
  const tone = {
    primary: "bg-brand text-white shadow-sm hover:brightness-110",
    secondary: "border border-slate-300 bg-surface text-slate-700 shadow-sm hover:border-slate-400 hover:bg-slate-50",
    danger: "border border-rose-200 bg-surface text-rose-700 shadow-sm hover:border-rose-600 hover:bg-rose-600 hover:text-white",
    ghost: "text-slate-600 hover:bg-slate-100 hover:text-ink",
  }[variant];
  const shape = { sm: "min-h-8 px-2.5 text-[0.8125rem]", md: "min-h-10 px-3.5 text-sm", lg: "min-h-12 px-6 text-sm" }[size];
  return `inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-xl font-semibold transition active:translate-y-px disabled:pointer-events-none disabled:opacity-50 ${shape} ${tone}`;
};

export function Button({ variant = "primary", size = "md", busy, className = "", children, ...props }: ButtonProps) {
  return (
    <button type="button" {...props} disabled={busy || props.disabled} className={`${buttonClass(variant, size)} ${className}`}>
      {busy && <span className={variant === "primary" || variant === "danger" ? "[&_.loader-ring]:!border-white/30 [&_.loader-ring]:!border-t-white" : ""}><LogoMark size="size-5" /></span>}
      {children}
    </button>
  );
}

export const ErrorNote = ({ message }: { message?: string }) =>
  message ? (
    <p role="alert" className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
      <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" /><span>{message}</span>
    </p>
  ) : null;

export const Notice = ({ children }: { children: ReactNode }) => (
  <p role="status" className="flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-900">
    <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden="true" /><span>{children}</span>
  </p>
);

export const Spinner = () => <Loader compact />;

/** Placeholder rows, with the mark over them, while a table or list loads. */
export const Skeleton = ({ lines = 6 }: { lines?: number }) => (
  <div role="status" aria-label="Loading" className="panel relative min-h-40 overflow-hidden p-5">
    <div className="animate-pulse space-y-4" aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => <div key={i} className="h-4 rounded bg-slate-100" style={{ width: `${95 - ((i * 17) % 40)}%` }} />)}
    </div>
    <div className="absolute inset-0 flex items-center justify-center"><LogoMark size="size-14" /></div>
  </div>
);

export const Empty = ({ title = "Nothing here yet.", children }: { title?: string; children?: ReactNode }) => (
  <div className="rounded-2xl border border-dashed border-slate-300 bg-surface/60 px-6 py-10 text-center">
    <Inbox className="mx-auto mb-3 size-7 text-slate-300" aria-hidden="true" />
    <p className="text-sm font-medium text-slate-600">{title}</p>
    {children && <div className="mt-2 text-sm text-slate-500">{children}</div>}
  </div>
);

// ------------------------------------------------------------------ status
const TONE = {
  good: "bg-emerald-50 text-emerald-800 ring-emerald-600/20", info: "bg-sky-50 text-sky-800 ring-sky-600/20",
  warn: "bg-amber-50 text-amber-900 ring-amber-600/25", bad: "bg-rose-50 text-rose-800 ring-rose-600/20",
  quiet: "bg-slate-100 text-slate-700 ring-slate-500/20",
};
const STATUS: Record<string, keyof typeof TONE> = {};
for (const [tone, words] of Object.entries({
  good: "confirmed available active completed paid approved done served resolved returned cleaned quoted yes",
  info: "checked_in occupied open in_progress assigned reserved processing sending accepted preparing ready placed claimed",
  warn: "dirty cleaning pending partially_paid awaiting_payment requested reported submitted draft high maintenance new",
  bad: "cancelled rejected suspended urgent critical failed refused no_show deactivated out_of_service expired damaged",
})) for (const word of words.split(" ")) STATUS[word] = tone as keyof typeof TONE;

export const Badge = ({ value }: { value: string }) => (
  <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONE[STATUS[value] ?? "quiet"]}`}>
    <span className="size-1.5 rounded-full bg-current opacity-70" aria-hidden="true" />
    {label(value)}
  </span>
);

/** A person's picture, or their initials when they have none (or it cannot be loaded). */
export function Avatar({ name, src, className = "size-8" }: { name: string; src?: string | null; className?: string }) {
  const [broken, setBroken] = useState("");
  return (
    <span aria-hidden="true" className={`inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-ink/[0.09] text-xs font-semibold uppercase text-ink-700 ${className}`}>
      {src && src !== broken
        ? <img src={src} alt="" className="size-full object-cover" onError={() => setBroken(src)} />
        : name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("") || "?"}
    </span>
  );
}

/** A headline number. Use several side by side in a StatStrip. */
export function Stat({ title, value, hint, strong }: { title: string; value: ReactNode; hint?: ReactNode; strong?: boolean }) {
  return (
    <div className={`bg-surface px-5 py-4 ${strong ? "ring-2 ring-inset ring-brand/30" : ""}`}>
      <dt className="text-[0.6875rem] font-semibold uppercase tracking-[0.12em] text-slate-500">{title}</dt>
      <dd className="mt-1.5 text-2xl font-bold tracking-tight text-ink">{value}</dd>
      {hint && <dd className="mt-0.5 text-xs text-slate-500">{hint}</dd>}
    </div>
  );
}

export const StatStrip = ({ children }: { children: ReactNode }) => (
  <dl className="grid grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] gap-px overflow-hidden rounded-2xl border border-line bg-line shadow-card">{children}</dl>
);

// ------------------------------------------------------------------ menus
/** Further actions behind one button. Fixed positioning keeps it clear of scrolling containers. */
export function Menu({ label: name = "More actions", trigger, triggerClass, panelClass = "min-w-48", align = "right", children }: {
  label?: string; trigger?: ReactNode; triggerClass?: string; panelClass?: string; align?: "left" | "right"; children: ReactNode;
}) {
  const [at, setAt] = useState<{ top?: number; bottom?: number; right?: number; left?: number; maxHeight: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!at) return;
    const close = (e?: Event) => {
      if (e?.target instanceof Node && (list.current?.contains(e.target) || button.current?.contains(e.target))) return;
      setAt(null);
    };
    const key = (e: KeyboardEvent) => e.key === "Escape" && (setAt(null), button.current?.focus());
    document.addEventListener("mousedown", close);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    window.addEventListener("keydown", key);
    list.current?.querySelector<HTMLElement>("button, a")?.focus();
    return () => {
      document.removeEventListener("mousedown", close);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
      window.removeEventListener("keydown", key);
    };
  }, [at]);
  const toggle = () => {
    if (at) return setAt(null);
    const box = button.current!.getBoundingClientRect();
    const side = align === "left" ? { left: Math.max(8, box.left) } : { right: Math.max(8, window.innerWidth - box.right) };
    // open towards whichever side of the button has more room
    const below = window.innerHeight - box.bottom, above = box.top;
    setAt(below < 260 && above > below
      ? { ...side, bottom: window.innerHeight - box.top + 4, maxHeight: above - 12 }
      : { ...side, top: box.bottom + 4, maxHeight: below - 12 });
  };
  return (
    <>
      <button ref={button} type="button" aria-label={name} aria-haspopup="true" aria-expanded={!!at} onClick={toggle}
        className={triggerClass ?? `${buttonClass("secondary", "sm")} !px-2`}>
        {trigger ?? <MoreHorizontal className="size-4" />}
      </button>
      {at && (
        <div ref={list} style={at} onClick={() => setAt(null)}
          className={`${panelClass} fixed z-50 flex flex-col gap-0.5 overflow-y-auto rounded-xl border border-line bg-surface p-1.5 text-left text-ink shadow-float [&>a]:flex [&>a]:items-center [&>a]:gap-2 [&>a]:rounded-lg [&>a]:px-3 [&>a]:py-2 [&>a]:text-sm [&>a:hover]:bg-slate-100 [&>button]:w-full [&>button]:justify-start [&>button]:shrink-0 [&>button]:border-0 [&>button]:shadow-none`}>
          {children}
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------ tables
export type Column = { key: string; title?: string; render?: (row: Row) => ReactNode; align?: "right" };

const AMOUNT = /^(amount|total|price|base_price|effective_price|price_per_night|price_per_day|amount_paid|paid|balance|owed|cost|book_value|net|basic|tax_amount|outstanding|credits|quoted_amount|opening_balance|expected_balance|actual_balance|discrepancy|quantity|min_level)$/;
const PEOPLE = /^(full_name|guest|guest_name|organiser_name|name_of_staff|client_name|claimant_name)$/;

function Cell({ column, row }: { column: Column; row: Row }) {
  if (column.render) return <>{column.render(row)}</>;
  const v = row[column.key];
  if (v === null || v === undefined || v === "") return <span className="text-slate-400">—</span>;
  if (typeof v === "boolean") return <span className={v ? "text-emerald-700" : "text-slate-500"}>{v ? "Yes" : "No"}</span>;
  if (column.key === "status" || column.key === "priority") return <Badge value={String(v)} />;
  if (column.key === "role") return <>{label(String(v))}</>; // stored as codes like tenant_admin
  if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T/.test(v)) return <>{new Date(v).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</>;
  if (PEOPLE.test(column.key)) {
    return <span className="inline-flex items-center gap-2.5 font-medium"><Avatar name={String(v)} src={column.key === "full_name" ? row.avatar : row.guest_avatar} />{String(v)}</span>;
  }
  return <>{String(v)}</>;
}

const sortValue = (v: unknown) => (typeof v === "string" && v !== "" && !Number.isNaN(Number(v)) ? Number(v) : v);

export function Table({ columns, data, onRow, actions, search = true, title }: {
  columns: Column[];
  data: Row[];
  onRow?: (row: Row) => void;
  actions?: (row: Row) => ReactNode;
  /** set false where the page already searches on the server */
  search?: boolean;
  title?: string;
}) {
  const [filter, setFilter] = useState("");
  const [sort, setSort] = useState<{ key: string; down: boolean } | null>(null);
  if (!data.length) return <Empty />;

  const needle = filter.trim().toLowerCase();
  let shown = needle ? data.filter((row) => columns.some((c) => String(row[c.key] ?? "").toLowerCase().includes(needle))) : data;
  if (sort) {
    shown = [...shown].sort((a, b) => {
      const x: any = sortValue(a[sort.key]), y: any = sortValue(b[sort.key]);
      if (x === y) return 0;
      if (x === null || x === undefined || x === "") return 1;
      if (y === null || y === undefined || y === "") return -1;
      return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y))) * (sort.down ? -1 : 1);
    });
  }
  const right = (c: Column) => c.align === "right" || (!c.render && AMOUNT.test(c.key));
  const toolbar = search && data.length > 5;

  return (
    <div className="panel overflow-hidden">
      {(title || toolbar) && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
          {title ? <h2 className="section-title">{title}</h2> : <span className="text-xs text-slate-500">{shown.length} shown</span>}
          {toolbar && (
            <label className="relative w-full sm:w-64">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
              <input type="search" className="input !min-h-9 !pl-9" aria-label="Filter these rows" placeholder="Enter your filter"
                value={filter} onChange={(e) => setFilter(e.target.value)} />
            </label>
          )}
        </div>
      )}
      <div className="max-md:divide-y max-md:divide-line md:overflow-x-auto">
        <table className="data-table w-full text-left text-sm max-md:divide-y max-md:divide-line">
          <thead className="border-b border-line bg-slate-50/80">
            <tr>
              {columns.map((c) => (
                <th key={c.key} aria-sort={sort?.key === c.key ? (sort.down ? "descending" : "ascending") : undefined}
                  className={`whitespace-nowrap px-4 py-3 text-[0.6875rem] font-semibold uppercase tracking-[0.1em] text-slate-500 ${right(c) ? "text-right" : ""}`}>
                  <button type="button" className="inline-flex items-center gap-1 hover:text-ink"
                    onClick={() => setSort((s) => (s?.key !== c.key ? { key: c.key, down: false } : s.down ? null : { key: c.key, down: true }))}>
                    {c.title ?? label(c.key)}
                    {sort?.key === c.key && (sort.down ? <ArrowDown className="size-3" /> : <ArrowUp className="size-3" />)}
                  </button>
                </th>
              ))}
              {actions && <th className="px-4 py-2.5"><span className="sr-only">Actions</span></th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {shown.map((row, i) => (
              <tr key={row.id ?? i} onClick={() => onRow?.(row)} tabIndex={onRow ? 0 : undefined}
                onKeyDown={(e) => onRow && e.key === "Enter" && e.target === e.currentTarget && onRow(row)}
                className={`transition-colors ${onRow ? "cursor-pointer hover:bg-slate-50 focus-visible:bg-slate-50" : "hover:bg-slate-50/60"}`}>
                {columns.map((c) => (
                  <td key={c.key} data-label={c.title ?? label(c.key)}
                    className={`px-4 py-3 align-middle ${right(c) ? "whitespace-nowrap text-right tabular-nums" : ""}`}>
                    <span className="min-w-0 break-words"><Cell column={c} row={row} /></span>
                  </td>
                ))}
                {actions && (
                  <td data-actions className="px-4 py-2.5" onClick={(e) => e.stopPropagation()}>
                    <div className="flex flex-wrap justify-end gap-1.5">{actions(row)}</div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {!shown.length && <p className="px-4 py-8 text-center text-sm text-slate-500">No row matches “{filter}”.</p>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ dialogs
/** A centred dialog, or with `side` a drawer that slides in for working through one record. */
export function Modal({ title, open, onClose, children, side }: {
  title: string; open: boolean; onClose: () => void; children: ReactNode; side?: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement as HTMLElement | null;
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") return close.current();
      if (e.key !== "Tab" || !box.current) return;
      // keep the keyboard inside the dialog
      const all = box.current.querySelectorAll<HTMLElement>("a[href], button:not(:disabled), input:not(:disabled), select, textarea, [tabindex='0']");
      const first = all[0], last = all[all.length - 1];
      if (!first) return;
      if (!box.current.contains(document.activeElement) || (e.shiftKey && document.activeElement === first)) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", key);
    const scroll = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    box.current?.focus();
    return () => {
      window.removeEventListener("keydown", key);
      document.body.style.overflow = scroll;
      before?.focus?.();
    };
  }, [open]);

  return createPortal(
    <AnimatePresence>
      {open && (
        <motion.div className={`fixed inset-0 z-[60] flex bg-navy/45 backdrop-blur-[2px] ${side ? "justify-end" : "items-end justify-center overflow-y-auto sm:items-start sm:p-4"}`}
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={onClose}>
          <motion.div ref={box} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title} onMouseDown={(e) => e.stopPropagation()}
            className={side
              ? "flex h-full w-full max-w-2xl flex-col bg-surface shadow-float outline-none"
              : "flex max-h-[92vh] w-full max-w-xl flex-col rounded-t-2xl bg-surface shadow-float outline-none sm:my-8 sm:max-h-none sm:rounded-2xl"}
            initial={side ? { x: 48 } : { y: 20 }} animate={side ? { x: 0 } : { y: 0 }} transition={{ duration: 0.18 }}>
            <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-4">
              <h2 className="text-lg font-semibold">{title}</h2>
              <button type="button" aria-label="Close" onClick={onClose} className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-ink"><X className="size-5" /></button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-5">{children}</div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>,
    document.body,
  );
}

type Question = { message: string; yes: string; answer: (ok: boolean) => void };
let question: Question | null = null;
const listeners = new Set<() => void>();
const ask = (next: Question | null) => {
  question = next;
  listeners.forEach((l) => l());
};

/** Ask before something that is hard to undo. Falls back to the browser's own question if no host is mounted. */
export function confirmAction(message: string, yes = "Confirm"): Promise<boolean> {
  if (!listeners.size) return Promise.resolve(window.confirm(message));
  question?.answer(false);
  return new Promise((resolve) => ask({ message, yes, answer: (ok) => (ask(null), resolve(ok)) }));
}

export function ConfirmHost() {
  const current = useSyncExternalStore((l) => (listeners.add(l), () => listeners.delete(l)), () => question);
  return (
    <Modal title="Please confirm" open={!!current} onClose={() => current?.answer(false)}>
      <p className="text-sm text-slate-700">{current?.message}</p>
      <div className="mt-5 flex justify-end gap-2">
        <Button variant="secondary" onClick={() => current?.answer(false)}>Go back</Button>
        <Button onClick={() => current?.answer(true)}>{current?.yes}</Button>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ forms

export type Field = {
  name: string;
  label?: string;
  type?: "text" | "email" | "password" | "number" | "money" | "date" | "time" | "textarea" | "select" | "checkbox" | "ref" | "multiref" | "weekdays" | "lines" | "file" | "checks" | "color";
  options?: (string | { value: string; label: string })[];
  /** for ref/multiref: list endpoint and how to caption each row */
  endpoint?: string;
  caption?: (row: Row) => string;
  valueKey?: string;
  fields?: Field[]; // for lines
  required?: boolean;
  default?: unknown;
  help?: string;
  /** replaces the usual "Enter your …" */
  placeholder?: string;
};

/** A label as it reads in the middle of a sentence ("Full name" → "full name", "WhatsApp number" unchanged). */
const inSentence = (text: string) => (/^[A-Z][A-Za-z]*[A-Z]/.test(text) ? text : text.charAt(0).toLowerCase() + text.slice(1));
const nameOf = (field: Field) => inSentence(field.label ?? label(field.name));

/** A password box whose contents can be shown while typing. */
export function PasswordInput({ className = "", ...props }: InputHTMLAttributes<HTMLInputElement>) {
  const [shown, setShown] = useState(false);
  const Icon = shown ? EyeOff : Eye;
  return (
    <span className="relative block">
      <input {...props} type={shown ? "text" : "password"} className={`input !pr-11 ${className}`} />
      {/* named without the word "password", so the box stays the only thing found by that label */}
      <button type="button" aria-label={shown ? "Hide characters" : "Show characters"} title={shown ? "Hide" : "Show"} aria-pressed={shown}
        onClick={() => setShown(!shown)} className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-r-lg text-slate-500 hover:text-ink">
        <Icon className="size-4.5" aria-hidden="true" />
      </button>
    </span>
  );
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function RefSelect({ field, value, onChange }: { field: Field; value: any; onChange: (v: any) => void }) {
  const { data, error } = useData(`${field.endpoint}${field.endpoint!.includes("?") ? "&" : "?"}page_size=100`);
  const options = rows(data).map((row) => {
    const v = row[field.valueKey ?? "id"];
    return { v, text: field.caption?.(row) ?? row.name ?? row.full_name ?? v };
  });
  if (field.type === "multiref") {
    const chosen: any[] = value ?? [];
    return (
      <SearchableList count={options.length}>{(q) => <>
        {options.filter(({ text }) => String(text).toLowerCase().includes(q)).map(({ v, text }) => (
          <label key={v} className="flex items-center gap-2">
            <input type="checkbox" checked={chosen.includes(v)}
              onChange={(e) => onChange(e.target.checked ? [...chosen, v] : chosen.filter((c) => c !== v))} />
            {text}
          </label>
        ))}
        {data && !options.length && <span className="text-slate-500">Nothing to choose yet.</span>}
        <ErrorNote message={error} />
      </>}</SearchableList>
    );
  }
  return (
    <>
      <select className="input" required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Select your {nameOf(field)}</option>
        {options.map(({ v, text }) => <option key={v} value={v}>{text}</option>)}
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
    <SearchableList count={options.length}>{(q) => <>
      {options.filter((option) => label(option.replace(".", ": ")).toLowerCase().includes(q)).map((option) => (
        <label key={option} className="flex items-center gap-2">
          <input type="checkbox" checked={chosen.includes(option)}
            onChange={(e) => onChange(e.target.checked ? [...chosen, option] : chosen.filter((c) => c !== option))} />
          {label(option.replace(".", ": "))}
        </label>
      ))}
      <ErrorNote message={error} />
    </>}</SearchableList>
  );
}

/** A tick-list in a bordered box. With many entries a search box appears above it, and typing narrows the list. */
function SearchableList({ count, children }: { count: number; children: (query: string) => ReactNode }) {
  const [q, setQ] = useState("");
  return (
    <div className="rounded-xl border border-line bg-slate-50/60 text-sm">
      {count > 8 && (
        <input type="search" aria-label="Search the list" className="input !rounded-b-none !border-0 !border-b !border-line" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />
      )}
      <div className="grid max-h-60 gap-x-4 gap-y-2 overflow-y-auto p-3 sm:grid-cols-2">{children(q.trim().toLowerCase())}</div>
    </div>
  );
}

/** Drag a picture onto the box, or click it to choose one. Shows the picture and its name, and can clear it. */
function DropZone({ value, onChange, required }: { value: any; onChange: (v: any) => void; required?: boolean }) {
  const [over, setOver] = useState(false);
  const picked = value instanceof File ? value : null;
  const preview = useMemo(() => (picked ? URL.createObjectURL(picked) : typeof value === "string" && value ? value : ""), [picked, value]);
  const take = (file?: File | null) => { if (file && /^image\/(jpeg|png|webp)$/.test(file.type)) onChange(file); };
  return (
    <label onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); take(e.dataTransfer.files?.[0]); }}
      className={`flex cursor-pointer items-center gap-4 rounded-xl border-2 border-dashed p-4 text-sm transition focus-within:ring-2 ${over ? "border-[var(--brand)] bg-[var(--brand)]/10" : "border-line hover:border-slate-400"}`}>
      {preview ? <img src={preview} alt="" className="size-16 rounded-lg object-cover" /> : <span aria-hidden="true" className="grid size-16 place-items-center rounded-lg bg-slate-100 text-2xl text-slate-400">+</span>}
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{picked ? picked.name : "Drop a picture here, or click to choose"}</span>
        <span className="block text-slate-500">JPEG, PNG or WebP</span>
      </span>
      <input className="sr-only" type="file" accept="image/jpeg,image/png,image/webp" required={required && !preview} onChange={(e) => take(e.target.files?.[0])} />
    </label>
  );
}

/** The browser's own colour picker (every colour, not a short list), with the hex code beside it. */
function ColorPicker({ value, onChange, label: what, fallback }: { value: any; onChange: (v: string) => void; label: string; fallback: string }) {
  const hex = /^#[0-9a-f]{6}$/i.test(value ?? "") ? String(value) : fallback;
  return (
    <div className="flex items-center gap-3">
      <input type="color" aria-label={`Pick the ${what}`} value={hex} onChange={(e) => onChange(e.target.value)}
        className="h-11 w-16 cursor-pointer rounded-lg border border-line bg-surface p-1" />
      <input className="input max-w-36 font-mono uppercase" aria-label={`The ${what} as a hex code`} maxLength={7} value={value ?? hex}
        onChange={(e) => onChange(e.target.value.startsWith("#") ? e.target.value : `#${e.target.value}`)} />
      <span aria-hidden="true" className="size-8 rounded-full border border-line" style={{ background: hex }} />
    </div>
  );
}

function Control({ field, value, onChange }: { field: Field; value: any; onChange: (v: any) => void }) {
  const type = field.type ?? "text";
  const placeholder = field.placeholder ?? `Enter your ${nameOf(field)}`;
  // any field that holds a phone number asks for the country code first
  if (type === "text" && /(^|_)(phone|whatsapp|mobile)/.test(field.name)) return <PhoneInput value={value} onChange={onChange} required={field.required} label={nameOf(field)} />;
  if (type === "checks") return <Checks field={field} value={value} onChange={onChange} />;
  if (type === "color") return <ColorPicker value={value} onChange={onChange} label={nameOf(field)} fallback={String(field.default ?? "#0f4c81")} />;
  if (type === "file") return <DropZone value={value} required={field.required} onChange={onChange} />;
  if (type === "ref" || type === "multiref") return <RefSelect field={field} value={value} onChange={onChange} />;
  if (type === "select")
    return (
      <select className="input" required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Select your {nameOf(field)}</option>
        {field.options!.map((o) => {
          const option = typeof o === "string" ? { value: o, label: label(o) } : o;
          return <option key={option.value} value={option.value}>{option.label}</option>;
        })}
      </select>
    );
  if (type === "textarea")
    return <textarea className="input" rows={3} placeholder={placeholder} required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  if (type === "checkbox")
    return <input type="checkbox" className="switch" checked={!!value} onChange={(e) => onChange(e.target.checked)} />;
  if (type === "weekdays")
    return (
      <div className="flex flex-wrap gap-2 text-sm">
        {WEEKDAYS.map((day, i) => (
          <label key={day} className="flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 has-checked:border-brand has-checked:bg-brand/5">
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
          <div key={i} className="flex flex-wrap items-end gap-2 rounded-xl border border-line bg-slate-50/60 p-3">
            {field.fields!.map((sub) => (
              <div key={sub.name} className="min-w-32 flex-1">
                <span className="text-xs text-slate-500">{sub.label ?? label(sub.name)}</span>
                <Control field={sub} value={line[sub.name]}
                  onChange={(v) => onChange(lines.map((l, j) => (j === i ? { ...l, [sub.name]: v } : l)))} />
              </div>
            ))}
            {lines.length > 1 && <Button variant="ghost" onClick={() => onChange(lines.filter((_, j) => j !== i))}>Remove</Button>}
          </div>
        ))}
        <Button variant="secondary" size="sm" onClick={() => onChange([...lines, {}])}>Add line</Button>
      </div>
    );
  }
  if (type === "password")
    return <PasswordInput autoComplete={field.name === "password" ? "current-password" : "new-password"} placeholder={placeholder} required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  return (
    <input className="input" type={type === "money" ? "number" : type} step={type === "money" ? "0.01" : undefined}
      autoComplete={type === "email" ? "email" : undefined} placeholder={placeholder} required={field.required} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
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
    const emptied = v === "" && !!initial[f.name] && ["text", "textarea", "email", "number", undefined].includes(f.type);
    if (v !== undefined && (v !== "" || emptied)) out[f.name] = v;
  }
  return out;
}

const WIDE = ["textarea", "lines", "checks", "weekdays", "checkbox", "multiref", "file", "color"];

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
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const send = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    setProblems({});
    try {
      await onSubmit(clean(values, fields, initial));
    } catch (err: any) {
      // a message about one field goes under that field; a wrong password or code goes under the box that holds it
      const detail = err?.data?.detail;
      const byField: Record<string, string> = {};
      const rest: string[] = [];
      if (detail && typeof detail === "object" && !Array.isArray(detail)) {
        for (const [k, v] of Object.entries(detail)) {
          const text = (Array.isArray(v) ? v : [v]).map(String).join(" ");
          if (fields.some((f) => f.name === k)) byField[k] = text;
          else rest.push(text);
        }
      }
      const secret = fields.find((f) => /^(password|old_password|otp|code)$/.test(f.name));
      if (!Object.keys(byField).length && secret && (err?.status === 401 || /credential|password|otp|mfa|code/i.test(err?.code ?? ""))) byField[secret.name] = err.message;
      if (Object.keys(byField).length) {
        setProblems(byField);
        setError(rest.join(" "));
      } else setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  // two columns where there is room for them and enough fields to make it worthwhile
  const paired = fields.length > 3;
  return (
    <form onSubmit={send} className="@container space-y-4">
      <div className={`grid gap-4 ${paired ? "@md:grid-cols-2" : ""}`}>
        {fields.map((f) => {
          const Wrap = f.type === "lines" || f.type === "weekdays" || f.type === "checks" || f.type === "multiref" ? "div" : "label";
          const tick = f.type === "checkbox";
          return (
            <Wrap key={f.name} data-invalid={problems[f.name] ? "" : undefined} className={`block min-w-0 ${paired && WIDE.includes(f.type ?? "") ? "@md:col-span-2" : ""} ${tick ? "flex items-center gap-2.5 [&>input]:order-first" : ""}`}>
              <span className={`block text-sm font-medium text-slate-700 ${tick ? "" : "mb-1.5"}`}>
                {f.label ?? label(f.name)}{f.required && <span className="text-rose-600"> *</span>}
              </span>
              <Control field={f} value={values[f.name]} onChange={(v) => (setProblems((p) => (p[f.name] ? { ...p, [f.name]: "" } : p)), setValues((s) => ({ ...s, [f.name]: v })))} />
              {problems[f.name] && <span role="alert" className="mt-1.5 flex items-start gap-1.5 text-xs font-medium text-rose-600"><AlertCircle className="mt-px size-3.5 shrink-0" aria-hidden="true" />{problems[f.name]}</span>}
              {f.help && <span className={`block text-xs leading-relaxed text-slate-500 ${tick ? "" : "mt-1.5"}`}>{f.help}</span>}
            </Wrap>
          );
        })}
      </div>
      <ErrorNote message={error} />
      <Button type="submit" busy={busy}>{submit}</Button>
    </form>
  );
}

// ------------------------------------------------------------------ page furniture
export const PageHeader = ({ title, description, children }: { title: string; description?: ReactNode; children?: ReactNode }) => (
  <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
    <div className="min-w-0">
      <h1 className="text-[1.75rem] font-bold leading-tight tracking-tight sm:text-[2rem]">{title}</h1>
      <span aria-hidden="true" className="mt-2 block h-1 w-10 rounded-full bg-brand" />
      {description && <p className="mt-1 max-w-2xl text-sm text-slate-500">{description}</p>}
    </div>
    {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
  </header>
);

/** A titled block of a settings-like page: words on the left, controls on the right on wide screens. */
export const Section = ({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) => (
  <section className="grid gap-4 border-t border-line py-6 first:border-t-0 first:pt-0 lg:grid-cols-[17rem_minmax(0,1fr)] lg:gap-8">
    <div>
      <h2 className="section-title">{title}</h2>
      {description && <p className="mt-1 text-sm leading-relaxed text-slate-500">{description}</p>}
    </div>
    <div className="card min-w-0 space-y-3">{children}</div>
  </section>
);

export function Tabs({ tabs, value, onChange, label: name }: {
  tabs: { value: string; label: ReactNode }[]; value: string; onChange: (value: string) => void; label: string;
}) {
  return (
    <div role="tablist" aria-label={name} className="flex gap-1 overflow-x-auto shadow-[inset_0_-1px_0_var(--color-line)]">
      {tabs.map((t) => (
        <button key={t.value} type="button" role="tab" aria-selected={value === t.value} onClick={() => onChange(t.value)}
          className={`whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium transition ${value === t.value ? "border-brand text-ink" : "border-transparent text-slate-500 hover:text-ink"}`}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Pager({ data, page, setPage }: { data: any; page: number; setPage: (n: number) => void }) {
  if (!data || Array.isArray(data) || (!data.next && !data.previous)) return null;
  return (
    <nav aria-label="Pages" className="mt-4 flex flex-wrap items-center justify-between gap-2 text-sm text-slate-500">
      <span>{data.count} records · page {page}</span>
      <div className="flex gap-2">
        <Button variant="secondary" size="sm" disabled={!data.previous} onClick={() => setPage(page - 1)}><ChevronLeft className="size-4" /> Previous</Button>
        <Button variant="secondary" size="sm" disabled={!data.next} onClick={() => setPage(page + 1)}>Next <ChevronRight className="size-4" /></Button>
      </div>
    </nav>
  );
}
