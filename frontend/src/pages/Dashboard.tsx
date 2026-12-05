import { motion } from "framer-motion";
import { Link } from "react-router-dom";
import type { Row } from "../lib/api";
import { Badge, ErrorNote, PageHeader, Spinner, Table, label, useData } from "../components/ui";

/** Single-series bar chart; each bar has a text value so nothing depends on colour or hover alone. */
function Bars({ title, points, unit }: { title: string; points: Row[]; unit?: string }) {
  const values = points.map((p) => Number(p.value));
  const max = Math.max(...values, 0);
  const total = values.reduce((a, b) => a + b, 0);
  return (
    <figure className="card">
      <figcaption className="mb-3 flex justify-between text-sm">
        <span className="font-medium">{title}</span>
        <span className="text-slate-500">Total {total.toLocaleString()} {unit}</span>
      </figcaption>
      <div className="flex h-32 items-end gap-1" role="img" aria-label={`${title}: ${points.map((p) => `${p.date} ${p.value}`).join(", ")}`}>
        {points.map((p, i) => (
          <div key={p.date} title={`${p.date}: ${p.value} ${unit ?? ""}`} className="flex h-full flex-1 items-end">
            <div className="w-full rounded-t bg-brand" style={{ height: max > 0 ? `${Math.max((values[i] / max) * 100, values[i] > 0 ? 3 : 0)}%` : 0 }} />
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between border-t border-slate-200 pt-1 text-xs text-slate-500">
        <span>{points[0]?.date}</span>
        <span>{points.at(-1)?.date}</span>
      </div>
    </figure>
  );
}

const bookingColumns = [{ key: "reference" }, { key: "guest" }, { key: "check_in" }, { key: "check_out" }, { key: "status" }];

export function Dashboard() {
  const { data, error, loading } = useData<Row>("dashboard/");
  if (loading) return <Spinner />;
  if (!data) return <ErrorNote message={error} />;
  const links: Row = { reservations: "reservations", reports: "reports", shifts: "shifts" };
  return (
    <>
      <PageHeader title="Dashboard">{data.date && <span className="text-sm text-slate-500">{data.date}</span>}</PageHeader>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {data.cards.map((c: Row, i: number) => {
          const body = (
            <>
              <p className="text-sm text-slate-500">{c.label}</p>
              <p className="mt-1 text-2xl font-semibold">{c.value}</p>
            </>
          );
          return (
            <motion.div key={c.key} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.03 }}>
              {c.link ? <Link className="card block h-full hover:border-brand" to={`/app/${links[c.link] ?? c.link}`}>{body}</Link> : <div className="card h-full">{body}</div>}
            </motion.div>
          );
        })}
      </div>
      {data.room_status && (
        <section className="card mt-4">
          <h2 className="mb-2 text-sm font-medium">Rooms now</h2>
          <div className="flex flex-wrap gap-3">
            {Object.entries(data.room_status).map(([status, n]) => (
              <span key={status} className="flex items-center gap-1 text-sm"><Badge value={status} /> {String(n)}</span>
            ))}
            {!Object.keys(data.room_status).length && <span className="text-sm text-slate-500">No rooms yet.</span>}
          </div>
        </section>
      )}
      {data.trends && (
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          {data.trends.bookings && <Bars title="Bookings made, last 14 days" points={data.trends.bookings} />}
          {data.trends.money_received && <Bars title="Money received (net), last 14 days" points={data.trends.money_received} unit={data.currency} />}
        </div>
      )}
      {data.lists && Object.entries(data.lists as Record<string, Row[]>).map(([name, list]) => (
        <section key={name} className="mt-4">
          <h2 className="mb-2 font-medium">{label(name)}</h2>
          <Table columns={bookingColumns} data={list} />
        </section>
      ))}
    </>
  );
}
