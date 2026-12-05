import { ArrowRight, BedDouble, CalendarClock, FileDown, Plus, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ChangeBooking } from "../components/ChangeBooking";
import { Avatar, Badge, Button, ErrorNote, Form, Modal, Notice, PageHeader, Pager, Skeleton, Spinner, Stat, StatStrip, Table, label, useData, type Field } from "../components/ui";

const METHODS = ["cash", "bank_transfer", "mobile_money", "card"];
const today = () => new Date().toLocaleDateString("en-CA");

/** Search real availability, pick a room (or bed), then book for a guest. */
function NewReservation({ onDone }: { onDone: () => void }) {
  const { me } = useAuth();
  const [search, setSearch] = useState<Row | null>(null);
  const [pick, setPick] = useState<{ room: string; bed?: string; title: string } | null>(null);
  const query = search ? new URLSearchParams(search as Record<string, string>).toString() : "";
  const result = useData(search ? `public/hotels/${me!.tenant}/availability/?${query}` : null);

  const book: Field[] = [
    { name: "guest", type: "ref", endpoint: "guests/", required: true, caption: (g) => `${g.full_name} ${g.phone || g.email || ""}`, help: "Add new guests under Guests first." },
    { name: "source", type: "select", options: ["walk_in", "phone"], default: "walk_in", required: true },
    { name: "package", type: "ref", endpoint: "packages/" },
    { name: "promo_code" },
    { name: "corporate_account", type: "ref", endpoint: "corporate-accounts/", help: "Cannot be combined with a package or promo code." },
    { name: "special_requests", type: "textarea" },
  ];

  if (pick)
    return (
      <>
        <p className="mb-3 text-sm text-slate-600">{pick.title}, {search!.check_in} to {search!.check_out}</p>
        <Form fields={book} submit="Create reservation" onSubmit={(v) =>
          post("reservations/", { ...v, check_in: search!.check_in, check_out: search!.check_out, adults: Number(search!.adults),
            items: [{ room: pick.room, ...(pick.bed ? { bed: pick.bed } : {}) }] }).then(onDone)} />
        <Button variant="secondary" className="mt-2" onClick={() => setPick(null)}>Back to rooms</Button>
      </>
    );

  const options = result.data
    ? [
        ...result.data.rooms.map((r: Row) => ({ key: r.id, room: r.id, title: `Room ${r.number} · ${r.category}`, price: r.stay_price })),
        ...result.data.shared_rooms.flatMap((r: Row) => r.free_beds.map((b: Row) => ({ key: b.id, room: r.id, bed: b.id, title: `Room ${r.number} bed ${b.label} · ${r.category}`, price: b.stay_price }))),
      ]
    : [];
  return (
    <>
      <Form submit="Check availability" onSubmit={async (v) => setSearch(v)} fields={[
        { name: "check_in", type: "date", required: true, default: today() },
        { name: "check_out", type: "date", required: true },
        { name: "adults", type: "number", required: true, default: 1 },
      ]} />
      <div className="mt-4 space-y-2">
        <ErrorNote message={result.error} />
        {result.loading && <Spinner />}
        {result.data && !options.length && <p className="text-sm text-slate-500">Nothing is free for those dates.</p>}
        {options.map((o) => (
          <button type="button" key={o.key} onClick={() => setPick(o)} className="flex w-full items-center justify-between gap-3 rounded-xl border border-line p-3.5 text-left text-sm transition hover:border-brand hover:bg-brand/5">
            <span>{o.title}</span>
            <span className="font-medium">{result.data.currency} {o.price}</span>
          </button>
        ))}
      </div>
    </>
  );
}

const nice = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

/** How much of a booking has been paid. The figure says it; the bar only helps the eye. */
function Paid({ row }: { row: Row }) {
  const share = Number(row.total) > 0 ? Math.min(100, (Number(row.amount_paid) / Number(row.total)) * 100) : 0;
  return (
    <span className="inline-block min-w-24 text-right">
      <span className="tabular-nums">{row.amount_paid}</span>
      <span aria-hidden="true" className="mt-1 block h-1 overflow-hidden rounded-full bg-accent/15"><span className="block h-full rounded-full bg-accent" style={{ width: `${share}%` }} /></span>
    </span>
  );
}

/** Before arrival: move a booked room or bed to another free one. The price stays. */
function SwapRoom({ id, onDone }: { id: string; onDone: () => void }) {
  const options = useData<Row[]>(`reservations/${id}/swap-options/`);
  const [picked, setPicked] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!options.data) return options.error ? <ErrorNote message={options.error} /> : <Spinner />;
  const choices = options.data.flatMap((a) => a.choices.map((c: Row) => ({
    key: `${a.allocation}|${c.room}|${c.bed ?? ""}`, label: `${a.title} → ${c.title}`,
  })));
  const swap = () => {
    const [allocation, room, bed] = picked.split("|");
    setBusy(true);
    setError("");
    post(`reservations/${id}/swap-room/`, { allocation, room, ...(bed && { bed }) })
      .then(onDone)
      .catch((e) => (setError(e.message), setBusy(false)));
  };
  if (!choices.length) return <p className="text-sm text-slate-500">No other room is free for these dates.</p>;
  return (
    <div className="space-y-2 rounded-xl border border-line bg-canvas p-4 text-sm">
      <select aria-label="Move to" className="input" value={picked} onChange={(e) => setPicked(e.target.value)}>
        <option value="">Choose the new room</option>
        {choices.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
      </select>
      <p className="text-slate-500">The agreed price does not change.</p>
      <ErrorNote message={error} />
      <Button busy={busy} disabled={!picked} onClick={swap}>Swap room</Button>
    </div>
  );
}

/** One booking: stay actions, folio, payments, cancellation and refunds. */
function ReservationDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const { can } = useAuth();
  const res = useData<Row>(`reservations/${id}/`);
  const reference = res.data?.reference;
  const folios = useData(reference ? `folios/?reference=${reference}` : null);
  const refunds = useData<Row>(can("payments.refund", "payments.view_all") ? `reservations/${id}/refunds/` : null);
  const [panel, setPanel] = useState("");
  const [quote, setQuote] = useState<Row | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [idempotency, setIdempotency] = useState(() => crypto.randomUUID());

  if (!res.data) return res.error ? <ErrorNote message={res.error} /> : <Spinner />;
  const r = res.data;
  const folio = rows(folios.data)[0];

  const done = (text: string) => {
    setPanel("");
    setError("");
    setMessage(text);
    setIdempotency(crypto.randomUUID());
    res.reload();
    folios.reload();
    refunds.reload();
    onChange();
  };
  const run = (path: string, body: Row, text: string) => post(path, body).then(() => done(text));
  const quick = (path: string, body: Row, text: string) => {
    setError("");
    run(path, body, text).catch((e) => setError(e.message));
  };
  const openRelease = async (kind: "cancel" | "no-show") => {
    setError("");
    try {
      setQuote(await api(`reservations/${id}/cancellation-quote/${kind === "no-show" ? "?no_show=true" : ""}`));
      setPanel(kind);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const cancellable = ["pending", "awaiting_payment", "confirmed", "partially_paid"].includes(r.status);
  const noShowable = ["confirmed", "partially_paid"].includes(r.status) && r.check_in <= today();
  const released = ["cancelled", "no_show", "refunded", "expired"].includes(r.status);
  const feeOwed = Math.max(Number(r.cancellation_fee) - Number(r.amount_paid), 0);
  const payable = folio ? folio.status === "open" : released ? feeOwed > 0 : r.status !== "checked_out";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <Avatar name={r.guest_name} src={r.guest_avatar} className="size-11 !text-sm" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold">{r.guest_name}</p>
          <p className="text-sm text-slate-500">{r.check_in} to {r.check_out} · {r.nights} night(s)</p>
        </div>
        <Badge value={r.status} />
      </div>
      <ul className="space-y-1.5 rounded-xl bg-canvas p-3.5 text-sm text-slate-700">
        {r.allocations.map((a: Row) => (
          <li key={a.id} className="flex items-center gap-2"><BedDouble className="size-4 shrink-0 text-slate-400" aria-hidden="true" />
            <span>Room {a.room_number}{a.bed_label ? ` bed ${a.bed_label}` : ""} · average {a.price_per_night} per night</span></li>
        ))}
      </ul>
      <StatStrip>
        <Stat title="Booking total" value={`${r.currency} ${r.total}`} />
        <Stat title="Paid" value={`${r.currency} ${r.amount_paid}`} />
        <Stat strong title={folio ? "Folio balance" : released ? "Fee still owed" : "Balance"}
          value={`${r.currency} ${folio ? folio.balance : released ? feeOwed.toFixed(2) : r.balance}`} />
      </StatStrip>
      {Number(r.cancellation_fee) > 0 && <p className="text-sm text-rose-700">Cancellation fee: {r.currency} {r.cancellation_fee}</p>}
      {message && <Notice>{message}</Notice>}
      <ErrorNote message={error} />

      <div className="flex flex-wrap gap-2 border-y border-line py-4">
        {can("checkin.manage") && ["confirmed", "partially_paid"].includes(r.status) && r.check_in <= today() && (
          <Button onClick={() => quick(`stays/${id}/check-in/`, {}, "Guest checked in.")}>Check in</Button>
        )}
        {can("checkin.manage") && r.status === "checked_in" && (
          <>
            <Button onClick={() => quick(`stays/${id}/check-out/`, {}, "Guest checked out.")}>Check out</Button>
            <Button variant="secondary" onClick={() => setPanel("extend")}>Extend stay</Button>
            <Button variant="secondary" onClick={() => setPanel("move")}>Move room</Button>
            {folio?.status === "open" && <Button variant="secondary" onClick={() => setPanel("charge")}>Add charge</Button>}
          </>
        )}
        {can("reservations.manage") && cancellable && (
          <>
            <Button variant="secondary" onClick={() => setPanel("change")}>Change dates or guests</Button>
            <Button variant="secondary" onClick={() => setPanel("swap")}>Swap room</Button>
          </>
        )}
        <Button variant="secondary" onClick={() => download(`reservations/${id}/invoice/`, `invoice-${r.reference}.pdf`).catch((e) => setError(e.message))}><FileDown className="size-4" aria-hidden="true" /> Invoice</Button>
        {can("payments.record_cash") && payable && (
          <Button variant="secondary" onClick={() => setPanel("pay")}>Record payment</Button>
        )}
        {can("reservations.manage") && cancellable && <Button variant="danger" onClick={() => openRelease("cancel")}>Cancel booking</Button>}
        {can("reservations.manage") && noShowable && <Button variant="danger" onClick={() => openRelease("no-show")}>No-show</Button>}
        {can("payments.refund") && Number(refunds.data?.refundable) > 0 && (
          <Button variant="secondary" onClick={() => setPanel("refund")}>Refund (up to {refunds.data!.refundable})</Button>
        )}
      </div>

      {panel === "change" && <ChangeBooking booking={r} onDone={() => done("Booking changed.")} />}
      {panel === "swap" && <SwapRoom id={id} onDone={() => done("Room swapped.")} />}
      {panel === "extend" && (
        <Form submit="Extend" fields={[{ name: "new_check_out", type: "date", required: true }]}
          onSubmit={(v) => run(`stays/${id}/extend/`, v, "Stay extended.")} />
      )}
      {panel === "move" && (
        <Form submit="Move guest" fields={[
          { name: "allocation", label: "From", type: "select", required: true,
            options: r.allocations.filter((a: Row) => a.is_active).map((a: Row) => ({ value: a.id, label: `Room ${a.room_number}` })) },
          { name: "room", label: "To", type: "ref", endpoint: "rooms/?status=available", required: true, caption: (x) => `Room ${x.number}` },
        ]} onSubmit={(v) => run(`stays/${id}/transfer/`, v, "Guest moved.")} />
      )}
      {panel === "charge" && folio && (
        <Form submit="Add charge" onSubmit={(v) => run(`folios/${folio.id}/charges/`, v, "Charge added.")} fields={[
          { name: "kind", type: "select", options: ["service", "restaurant", "minibar", "late_checkout", "adjustment"], required: true },
          { name: "description", required: true },
          { name: "amount", type: "money", required: true },
        ]} />
      )}
      {panel === "pay" && (
        <Form submit="Record payment" fields={[
          { name: "amount", type: "money", required: true },
          { name: "method", type: "select", options: METHODS, required: true },
          { name: "external_reference", label: "Transaction reference", help: "Required unless paid in cash. Cash needs your open shift." },
        ]} onSubmit={(v) => run("payments/", { ...v, reservation: id, idempotency_key: idempotency }, "Payment recorded.")} />
      )}
      {(panel === "cancel" || panel === "no-show") && quote && (
        <div className="rounded-xl border border-rose-200 bg-rose-50/40 p-4">
          <p className="mb-2 text-sm">Fee under hotel policy: <b>{quote.currency} {quote.fee}</b>. Refundable afterwards: <b>{quote.currency} {quote.refundable}</b>.</p>
          <Form submit={panel === "cancel" ? "Cancel booking" : "Mark as no-show"} fields={[
            { name: "reason" },
            ...(can("payments.refund") ? [{ name: "waive_fee", type: "checkbox", label: "Waive the fee (needs a reason)" } as Field] : []),
          ]} onSubmit={(v) => run(`reservations/${id}/${panel}/`, v, "Booking updated.")} />
        </div>
      )}
      {panel === "refund" && (
        <Form submit="Record refund" fields={[
          { name: "amount", type: "money", required: true, default: refunds.data!.refundable },
          { name: "method", type: "select", options: METHODS, required: true },
          { name: "reason", required: true },
          { name: "reference", help: "Send mobile money or bank refunds yourself, then enter the transaction reference here." },
        ]} onSubmit={(v) => run(`reservations/${id}/refunds/`, v, "Refund recorded.")} />
      )}

      {folio && (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Folio</h3>
          <Table search={false} data={folio.lines} columns={[{ key: "kind", render: (l) => label(l.kind) }, { key: "description" }, { key: "amount" }]} />
        </section>
      )}
      {!!refunds.data?.refunds.length && (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Refunds</h3>
          <Table search={false} data={refunds.data.refunds} columns={[{ key: "number" }, { key: "amount" }, { key: "method" }, { key: "reason" }]} />
        </section>
      )}
    </div>
  );
}

const STATUSES = ["pending", "awaiting_payment", "confirmed", "partially_paid", "checked_in", "checked_out", "cancelled", "no_show", "refunded", "expired"];

export function Reservations() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [typed, setTyped] = useState(params.get("search") ?? "");
  const [search, setSearch] = useState(params.get("search") ?? "");
  const [arriving, setArriving] = useState("");
  const [selected, setSelected] = useState<Row | null>(null);
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    const wait = setTimeout(() => (setSearch(typed.trim()), setPage(1)), 300); // not on every key
    return () => clearTimeout(wait);
  }, [typed]);
  // links from the header search and the dashboard: ?search=… and ?new=1
  useEffect(() => {
    const asked = params.get("search");
    if (asked === null && !params.has("new")) return;
    if (asked !== null) {
      setTyped(asked);
      setSearch(asked.trim());
      setPage(1);
    }
    if (params.get("new") === "1" && can("reservations.manage")) setCreating(true);
    setParams({}, { replace: true });
  }, [params, setParams, can]);
  const query = new URLSearchParams({
    page: String(page), ...(status && { status }), ...(search && { search }),
    ...(arriving && { arriving_from: arriving, arriving_to: arriving }),
  });
  const { data, error, reload, loading } = useData(`reservations/?${query}`);

  return (
    <>
      <PageHeader title="Reservations" description="Find a booking, then check in, take payment or change it.">
        {can("reservations.manage") && <Button onClick={() => setCreating(true)}><Plus className="size-4" /> New</Button>}
      </PageHeader>
      <div className="panel mb-4 flex flex-wrap items-center gap-2 p-3">
        <label className="relative min-w-52 flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
          <input aria-label="Search reservations" className="input !pl-9" type="search" placeholder="Enter your search: name, phone, email or reference"
            value={typed} onChange={(e) => setTyped(e.target.value)} />
        </label>
        <Button variant={arriving === today() ? "primary" : "secondary"} aria-pressed={arriving === today()}
          onClick={() => (setArriving(arriving === today() ? "" : today()), setPage(1))}><CalendarClock className="size-4" aria-hidden="true" /> Arriving today</Button>
        <input aria-label="Arriving on" title="Arriving on" className="input sm:!w-40" type="date" value={arriving}
          onChange={(e) => (setArriving(e.target.value), setPage(1))} />
        <select aria-label="Status filter" className="input sm:!w-48" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
      </div>
      <ErrorNote message={error} />
      {loading ? <Skeleton /> : (
        <>
          <Table search={false} data={rows(data)} onRow={setSelected} columns={[
            { key: "reference", render: (r) => <span className="font-mono text-[0.8125rem] font-semibold">{r.reference}</span> },
            { key: "guest_name", title: "Guest" },
            { key: "check_in", title: "Stay", render: (r) => (
              <span className="inline-flex flex-wrap items-center gap-1.5">{nice(r.check_in)}<ArrowRight className="size-3.5 text-slate-400" aria-label="to" />{nice(r.check_out)}</span>
            ) },
            { key: "total", align: "right" },
            { key: "amount_paid", title: "Paid", align: "right", render: (r) => <Paid row={r} /> },
            { key: "status" },
          ]} />
          <Pager data={data} page={page} setPage={setPage} />
        </>
      )}
      <Modal title="New reservation" open={creating} onClose={() => setCreating(false)}>
        <NewReservation onDone={() => (setCreating(false), reload())} />
      </Modal>
      <Modal side title={selected?.reference ?? ""} open={!!selected} onClose={() => setSelected(null)}>
        {selected && <ReservationDetail id={selected.id} onChange={reload} />}
      </Modal>
    </>
  );
}
