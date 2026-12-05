import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ChangeBooking } from "../components/ChangeBooking";
import { Badge, Button, ErrorNote, Form, Modal, Notice, PageHeader, Pager, Spinner, Table, label, useData, type Field } from "../components/ui";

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
          <button type="button" key={o.key} onClick={() => setPick(o)} className="card flex w-full justify-between text-left text-sm hover:border-brand">
            <span>{o.title}</span>
            <span className="font-medium">{result.data.currency} {o.price}</span>
          </button>
        ))}
      </div>
    </>
  );
}

function Money({ title, value, currency }: { title: string; value: string | number; currency: string }) {
  return (
    <div className="rounded-lg bg-slate-50 p-2">
      <p className="text-xs text-slate-500">{title}</p>
      <p className="font-semibold">{currency} {value}</p>
    </div>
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
    <div className="space-y-2 rounded-lg border p-3 text-sm">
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
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-600">{r.guest_name} · {r.check_in} to {r.check_out} · {r.nights} night(s)</p>
        <Badge value={r.status} />
      </div>
      <ul className="text-sm text-slate-600">
        {r.allocations.map((a: Row) => <li key={a.id}>Room {a.room_number}{a.bed_label ? ` bed ${a.bed_label}` : ""} · average {a.price_per_night} per night</li>)}
      </ul>
      <div className="grid grid-cols-3 gap-2">
        <Money title="Booking total" value={r.total} currency={r.currency} />
        <Money title="Paid" value={r.amount_paid} currency={r.currency} />
        <Money title={folio ? "Folio balance" : released ? "Fee still owed" : "Balance"}
          value={folio ? folio.balance : released ? feeOwed.toFixed(2) : r.balance} currency={r.currency} />
      </div>
      {Number(r.cancellation_fee) > 0 && <p className="text-sm text-rose-700">Cancellation fee: {r.currency} {r.cancellation_fee}</p>}
      {message && <Notice>{message}</Notice>}
      <ErrorNote message={error} />

      <div className="flex flex-wrap gap-2">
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
        <Button variant="secondary" onClick={() => download(`reservations/${id}/invoice/`, `invoice-${r.reference}.pdf`).catch((e) => setError(e.message))}>Invoice</Button>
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
        <div className="rounded-lg border border-rose-200 p-3">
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
          <Table data={folio.lines} columns={[{ key: "kind", render: (l) => label(l.kind) }, { key: "description" }, { key: "amount" }]} />
        </section>
      )}
      {!!refunds.data?.refunds.length && (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Refunds</h3>
          <Table data={refunds.data.refunds} columns={[{ key: "number" }, { key: "amount" }, { key: "method" }, { key: "reason" }]} />
        </section>
      )}
    </div>
  );
}

export function Reservations() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [arriving, setArriving] = useState("");
  useEffect(() => {
    const wait = setTimeout(() => (setSearch(typed.trim()), setPage(1)), 300); // not on every key
    return () => clearTimeout(wait);
  }, [typed]);
  const query = new URLSearchParams({
    page: String(page), ...(status && { status }), ...(search && { search }),
    ...(arriving && { arriving_from: arriving, arriving_to: arriving }),
  });
  const { data, error, reload, loading } = useData(`reservations/?${query}`);
  const [selected, setSelected] = useState<Row | null>(null);
  const [creating, setCreating] = useState(false);

  return (
    <>
      <PageHeader title="Reservations">
        <input aria-label="Search reservations" className="input !w-56" type="search" placeholder="Name, phone, email, reference"
          value={typed} onChange={(e) => setTyped(e.target.value)} />
        <input aria-label="Arriving on" title="Arriving on" className="input !w-40" type="date" value={arriving}
          onChange={(e) => (setArriving(e.target.value), setPage(1))} />
        <select aria-label="Status filter" className="input !w-44" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
          <option value="">All statuses</option>
          {["pending", "awaiting_payment", "confirmed", "partially_paid", "checked_in", "checked_out", "cancelled", "no_show", "refunded", "expired"].map((s) => (
            <option key={s} value={s}>{label(s)}</option>
          ))}
        </select>
        {can("reservations.manage") && <Button onClick={() => setCreating(true)}><Plus className="size-4" /> New</Button>}
      </PageHeader>
      <ErrorNote message={error} />
      {loading ? <Spinner /> : (
        <>
          <Table data={rows(data)} onRow={setSelected} columns={[
            { key: "reference" }, { key: "guest_name", title: "Guest" }, { key: "check_in" }, { key: "check_out" },
            { key: "total" }, { key: "amount_paid", title: "Paid" }, { key: "status" },
          ]} />
          <Pager data={data} page={page} setPage={setPage} />
        </>
      )}
      <Modal title="New reservation" open={creating} onClose={() => setCreating(false)}>
        <NewReservation onDone={() => (setCreating(false), reload())} />
      </Modal>
      <Modal title={selected?.reference ?? ""} open={!!selected} onClose={() => setSelected(null)}>
        {selected && <ReservationDetail id={selected.id} onChange={reload} />}
      </Modal>
    </>
  );
}
