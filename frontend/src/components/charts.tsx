/** Small charts drawn from real figures. One series each, so the title names it and no legend is needed. */
import { useId, useState } from "react";
import { label } from "./ui";

type Point = { date: string; value: string | number };

const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

function geometry(values: number[], width: number, height: number) {
  const top = Math.max(...values, 0), bottom = Math.min(...values, 0);
  const span = top - bottom || 1;
  const x = (i: number) => (values.length > 1 ? (i / (values.length - 1)) * width : width / 2);
  const y = (v: number) => height - ((v - bottom) / span) * height;
  const line = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(2)} ${y(v).toFixed(2)}`).join(" ");
  return { x, y, line, area: `${line} L${x(values.length - 1)} ${y(0)} L${x(0)} ${y(0)} Z`, top, zero: y(0) };
}

/** A thumbnail of the recent trend beside a headline number. The number carries the meaning. */
export function Sparkline({ points }: { points: Point[] }) {
  const values = points.map((p) => Number(p.value));
  if (values.length < 2 || values.every((v) => v === 0)) return null;
  const g = geometry(values, 100, 28);
  return (
    <svg viewBox="-1 -2 102 32" preserveAspectRatio="none" aria-hidden="true" className="h-8 w-24 text-accent">
      <path d={g.area} fill="currentColor" opacity="0.1" />
      <path d={g.line} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}

/** Change over days, with a crosshair that follows the pointer or the arrow keys, and the figures as a table. */
export function TrendChart({ title, points, unit = "" }: { title: string; points: Point[]; unit?: string }) {
  const gradient = useId();
  const [at, setAt] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const values = points.map((p) => Number(p.value));
  const total = values.reduce((a, b) => a + b, 0);
  const g = geometry(values, 600, 160);
  const shown = at === null ? null : points[at];
  const format = (v: number) => `${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}${unit ? ` ${unit}` : ""}`;

  return (
    <figure className="panel p-5">
      <figcaption className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-sm font-medium text-slate-500">{title}</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight">{format(shown ? Number(shown.value) : total)}</p>
          <p className="text-xs text-slate-500">{shown ? day(shown.date) : "Total for the period"}</p>
        </div>
        <button type="button" className="link text-xs" aria-pressed={table} onClick={() => setTable(!table)}>{table ? "Show chart" : "Show figures"}</button>
      </figcaption>
      {table ? (
        <div className="mt-3 h-44 overflow-y-auto">
          <table className="w-full text-sm tabular-nums">
            <thead className="sr-only"><tr><th>Date</th><th>Value</th></tr></thead>
            <tbody className="divide-y divide-line">
              {points.map((p) => <tr key={p.date}><td className="py-1 text-slate-500">{day(p.date)}</td><td className="py-1 text-right">{format(Number(p.value))}</td></tr>)}
            </tbody>
          </table>
        </div>
      ) : (
        <>
          <div className="relative mt-4 h-40 touch-pan-y" role="img" tabIndex={0}
            aria-label={`${title}: ${points.map((p) => `${p.date} ${p.value}`).join(", ")}`}
            onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)}
            onPointerMove={(e) => {
              const box = e.currentTarget.getBoundingClientRect();
              setAt(Math.max(0, Math.min(points.length - 1, Math.round(((e.clientX - box.left) / box.width) * (points.length - 1)))));
            }}
            onKeyDown={(e) => {
              if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
              e.preventDefault();
              setAt((i) => Math.max(0, Math.min(points.length - 1, (i ?? points.length - 1) + (e.key === "ArrowLeft" ? -1 : 1))));
            }}>
            <svg viewBox="0 0 600 160" preserveAspectRatio="none" className="size-full overflow-visible text-accent" aria-hidden="true">
              <defs>
                <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor="currentColor" stopOpacity="0.2" />
                  <stop offset="1" stopColor="currentColor" stopOpacity="0" />
                </linearGradient>
              </defs>
              {[0, 80].map((y) => <line key={y} x1="0" x2="600" y1={y} y2={y} className="stroke-slate-100" vectorEffect="non-scaling-stroke" />)}
              <line x1="0" x2="600" y1={g.zero} y2={g.zero} className="stroke-slate-300" vectorEffect="non-scaling-stroke" />
              {values.length > 1 && <path d={g.area} fill={`url(#${gradient})`} />}
              <path d={g.line} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
            </svg>
            {at !== null && (
              <>
                <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 w-px bg-slate-300" style={{ left: `${(g.x(at) / 600) * 100}%` }} />
                <span aria-hidden="true" className="pointer-events-none absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent ring-2 ring-white"
                  style={{ left: `${(g.x(at) / 600) * 100}%`, top: `${(g.y(values[at]) / 160) * 100}%` }} />
              </>
            )}
          </div>
          <div className="mt-2 flex justify-between text-xs text-slate-500">
            <span>{points[0] && day(points[0].date)}</span>
            <span>{points.length > 1 && day(points[points.length - 1].date)}</span>
          </div>
        </>
      )}
    </figure>
  );
}

const ROOM_TONE: Record<string, string> = {
  available: "bg-emerald-500", occupied: "bg-sky-600", reserved: "bg-violet-500", dirty: "bg-amber-500",
  cleaning: "bg-yellow-400", maintenance: "bg-orange-600", out_of_service: "bg-rose-600",
};

/** Share of rooms in each state: a single bar, with every state named and counted beneath. */
export function StatusBar({ counts }: { counts: Record<string, number> }) {
  const entries = Object.entries(counts).sort(([, a], [, b]) => b - a);
  const total = entries.reduce((sum, [, n]) => sum + n, 0);
  if (!total) return <p className="text-sm text-slate-500">No rooms yet.</p>;
  return (
    <>
      <div className="flex h-3 gap-0.5 overflow-hidden rounded-full" aria-hidden="true">
        {entries.map(([status, n]) => <span key={status} className={ROOM_TONE[status] ?? "bg-slate-400"} style={{ width: `${(n / total) * 100}%` }} />)}
      </div>
      <ul className="mt-4 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
        {entries.map(([status, n]) => (
          <li key={status} className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-slate-600"><span className={`size-2.5 rounded-sm ${ROOM_TONE[status] ?? "bg-slate-400"}`} aria-hidden="true" />{label(status)}</span>
            <span className="font-semibold tabular-nums">{n}</span>
          </li>
        ))}
      </ul>
    </>
  );
}
