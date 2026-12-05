import { Plus } from "lucide-react";
import { useState } from "react";
import { download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Badge, Button, ErrorNote, Form, Modal, Notice, PageHeader, Pager, Skeleton, Spinner, Stat, StatStrip, Table, label, useData, type Field } from "../components/ui";

const KINDS = ["family", "corporate", "tour", "event", "conference", "party"];
const METHODS = ["cash", "bank_transfer", "mobile_money", "card"];
const guestCaption = (g: Row) => `${g.full_name} ${g.phone || g.email || ""}`;

type Pick = { room: string; bed?: string; guest_name: string; adults: number };

/** Tick free rooms or beds for the dates, and name who sleeps in each if known. */
function RoomPicker({ checkIn, checkOut, submit, onSubmit }: { checkIn: string; checkOut: string; submit: string; onSubmit: (rooms: Row[]) => Promise<unknown> }) {
  const { me } = useAuth();
  const result = useData<Row>(`public/hotels/${me!.tenant}/availability/?check_in=${checkIn}&check_out=${checkOut}&adults=1`);
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const options = result.data
    ? [
        ...result.data.rooms.map((r: Row) => ({ key: r.id, room: r.id, title: `Room ${r.number} · ${r.category}`, price: r.stay_price })),
        ...result.data.shared_rooms.flatMap((r: Row) => r.free_beds.map((b: Row) => ({ key: b.id, room: r.id, bed: b.id, title: `Room ${r.number} bed ${b.label} · ${r.category}`, price: b.stay_price }))),
      ]
    : [];
  const chosen = Object.values(picks);
  const change = (key: string, part: Partial<Pick>) => setPicks({ ...picks, [key]: { ...picks[key], ...part } });
  const send = async () => {
    setError("");
    setBusy(true);
    try {
      await onSubmit(chosen.map((p) => ({ room: p.room, ...(p.bed ? { bed: p.bed } : {}), guest_name: p.guest_name, adults: p.adults })));
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (result.loading) return <Spinner />;
  return (
    <div className="space-y-2">
      <ErrorNote message={result.error || error} />
      {!options.length && <p className="text-sm text-slate-500">Nothing is free for those dates.</p>}
      {options.map((o) => (
        <div key={o.key} className="rounded-xl border border-line p-3.5 text-sm has-checked:border-brand has-checked:bg-brand/5">
          <label className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2">
              <input type="checkbox" checked={!!picks[o.key]} onChange={(e) => {
                const next = { ...picks };
                if (e.target.checked) next[o.key] = { room: o.room, bed: o.bed, guest_name: "", adults: 1 };
                else delete next[o.key];
                setPicks(next);
              }} />
              {o.title}
            </span>
            <span className="font-medium">{result.data!.currency} {o.price}</span>
          </label>
          {picks[o.key] && (
            <div className="mt-2 flex gap-2">
              <input className="input" aria-label={`Guest in ${o.title}`} placeholder="Enter your guest name (blank = organiser)"
                value={picks[o.key].guest_name} onChange={(e) => change(o.key, { guest_name: e.target.value })} />
              <input className="input !w-20" type="number" placeholder="Enter your adults" min={1} aria-label={`Adults in ${o.title}`}
                value={picks[o.key].adults} onChange={(e) => change(o.key, { adults: Number(e.target.value) })} />
            </div>
          )}
        </div>
      ))}
      <Button disabled={!chosen.length || busy} onClick={send}>{submit} ({chosen.length})</Button>
    </div>
  );
}

function NewGroup({ onDone }: { onDone: () => void }) {
  const [details, setDetails] = useState<Row | null>(null);
  const fields: Field[] = [
    { name: "name", required: true, label: "Group name" },
    { name: "kind", type: "select", options: KINDS, default: "family", required: true },
    { name: "organiser", type: "ref", endpoint: "guests/", required: true, caption: guestCaption, help: "The person responsible. Add them under Guests first." },
    { name: "corporate_account", type: "ref", endpoint: "corporate-accounts/" },
    { name: "check_in", type: "date", required: true },
    { name: "check_out", type: "date", required: true },
    { name: "notes", type: "textarea" },
  ];
  if (!details) return <Form fields={fields} submit="Choose rooms" onSubmit={async (v) => setDetails(v)} />;
  return (
    <>
      <p className="mb-3 text-sm text-slate-600">{details.name}, {details.check_in} to {details.check_out}</p>
      <RoomPicker checkIn={details.check_in} checkOut={details.check_out} submit="Create group"
        onSubmit={(picked) => post("groups/", { ...details, rooms: picked }).then(onDone)} />
      <Button variant="secondary" className="mt-2" onClick={() => setDetails(null)}>Back</Button>
    </>
  );
}

function GroupDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const { can } = useAuth();
  const { data: g, error, reload } = useData<Row>(`groups/${id}/`);
  const [panel, setPanel] = useState("");
  const [member, setMember] = useState<Row | null>(null);
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  const [idempotency, setIdempotency] = useState(() => crypto.randomUUID());

  if (!g) return error ? <ErrorNote message={error} /> : <Spinner />;
  const done = (text: string) => {
    setPanel("");
    setMember(null);
    setFailure("");
    setMessage(text);
    setIdempotency(crypto.randomUUID());
    reload();
    onChange();
  };
  const run = (path: string, body: Row, text: string) => post(`groups/${id}/${path}/`, body).then(() => done(text));
  const manage = can("reservations.manage");

  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-600">{label(g.kind)} · {g.organiser_name} · {g.check_in} to {g.check_out}</p>
      <StatStrip>
        <Stat title="Total" value={`${g.currency} ${g.total}`} />
        <Stat title="Paid" value={`${g.currency} ${g.paid}`} />
        <Stat strong title="Still owed" value={`${g.currency} ${g.owed}`} />
      </StatStrip>
      {message && <Notice>{message}</Notice>}
      <ErrorNote message={failure} />
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" onClick={() => download(`groups/${id}/rooming-list/`, `rooming-list-${g.reference}.csv`).catch((e) => setFailure(e.message))}>Download rooming list</Button>
        {can("payments.record_cash") && Number(g.owed) > 0 && <Button variant="secondary" onClick={() => setPanel("pay")}>Record payment</Button>}
        {manage && <Button variant="secondary" onClick={() => setPanel("add")}>Add rooms</Button>}
        {manage && g.rooms > 0 && <Button variant="danger" onClick={() => setPanel("cancel")}>Cancel group</Button>}
      </div>

      {panel === "pay" && (
        <Form submit="Record payment" onSubmit={(v) => run("payments", { ...v, idempotency_key: idempotency }, "Payment shared between the rooms.")} fields={[
          { name: "amount", type: "money", required: true, default: g.owed, help: "Applied to the oldest booking first. Each room gets its own receipt." },
          { name: "method", type: "select", options: METHODS, required: true },
          { name: "external_reference", label: "Transaction reference", help: "Required unless paid in cash. Cash needs your open shift." },
        ]} />
      )}
      {panel === "add" && (
        <RoomPicker checkIn={g.check_in} checkOut={g.check_out} submit="Add rooms"
          onSubmit={(picked) => run("add-rooms", { rooms: picked }, "Rooms added.")} />
      )}
      {panel === "cancel" && (
        <div className="rounded-xl border border-rose-200 bg-rose-50/40 p-4">
          <p className="mb-2 text-sm">Cancels every room not yet checked in. The hotel's cancellation fee applies to each.</p>
          <Form submit="Cancel these rooms" onSubmit={(v) => run("cancel", v, "Rooms cancelled.")} fields={[
            { name: "reason" },
            ...(can("payments.refund") ? [{ name: "waive_fee", type: "checkbox", label: "Waive the fees (needs a reason)" } as Field] : []),
          ]} />
        </div>
      )}
      {member && (
        <div className="rounded-xl border border-line bg-canvas p-4">
          <p className="mb-2 text-sm">Who is in room {member.room}? Now: {member.guest_name}</p>
          <Form key={member.reservation} submit="Save guest" fields={[
            { name: "guest", type: "ref", endpoint: "guests/", caption: guestCaption, label: "Existing guest" },
            { name: "guest_name", label: "Or a new name" },
          ]} onSubmit={(v) => run("assign-guest", { ...v, guest: v.guest || null, reservation: member.reservation }, "Guest saved.")} />
        </div>
      )}

      <Table data={g.rooming_list} onRow={manage ? (r) => (["pending", "awaiting_payment", "confirmed", "partially_paid"].includes(r.status)
        ? setMember(r) : setFailure("The guest can only be changed before check-in.")) : undefined} columns={[
        { key: "room", render: (r) => `${r.room}${r.bed ? ` bed ${r.bed}` : ""}` },
        { key: "guest_name", title: "Guest" }, { key: "reference" }, { key: "owed" },
        { key: "status", render: (r) => <Badge value={r.status} /> },
      ]} />
      <p className="text-xs text-slate-500">Check rooms in and out under Reservations. Select a room here to change who is staying in it.</p>
    </div>
  );
}

export function Groups() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const { data, error, reload, loading } = useData(`groups/?page=${page}`);
  const [selected, setSelected] = useState<Row | null>(null);
  const [creating, setCreating] = useState(false);

  return (
    <>
      <PageHeader title="Group bookings" description="Several rooms under one organiser, paid and managed together.">
        {can("reservations.manage") && <Button onClick={() => setCreating(true)}><Plus className="size-4" /> New group</Button>}
      </PageHeader>
      <ErrorNote message={error} />
      {loading ? <Skeleton /> : (
        <>
          <Table data={rows(data)} onRow={setSelected} columns={[
            { key: "reference" }, { key: "name" }, { key: "organiser_name", title: "Organiser" },
            { key: "check_in" }, { key: "check_out" }, { key: "rooms" },
          ]} />
          <Pager data={data} page={page} setPage={setPage} />
        </>
      )}
      <Modal title="New group booking" open={creating} onClose={() => setCreating(false)}>
        <NewGroup onDone={() => (setCreating(false), reload())} />
      </Modal>
      <Modal side title={selected ? `${selected.name} (${selected.reference})` : ""} open={!!selected} onClose={() => setSelected(null)}>
        {selected && <GroupDetail id={selected.id} onChange={reload} />}
      </Modal>
    </>
  );
}
