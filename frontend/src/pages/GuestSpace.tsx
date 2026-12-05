/** The guest's own area: what is coming up, their bookings, receipts and the problems they reported. Every list
 * comes from the `my/…` endpoints, which only ever return the signed-in guest's own records at their hotel. */
import { BedDouble, CalendarCheck, MessageSquare, Receipt, UserRound, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ChangeBooking } from "../components/ChangeBooking";
import { Badge, Button, Empty, ErrorNote, Form, Modal, PageHeader, Skeleton, Stat, StatStrip, Table, buttonClass, useData } from "../components/ui";

const CHANGEABLE = ["pending", "awaiting_payment", "confirmed", "partially_paid"];
const PAYABLE = ["pending", "awaiting_payment", "partially_paid"];
const upcoming = (r: Row) => [...CHANGEABLE, "checked_in"].includes(r.status) && r.check_out >= new Date().toLocaleDateString("en-CA");
const categories = ["room", "service", "staff", "billing", "noise", "other"];

function BookRoom({ quiet }: { quiet?: boolean }) {
  const { me } = useAuth();
  return <Link className={buttonClass(quiet ? "secondary" : "primary")} to={`/hotels/${me!.tenant}`}><BedDouble className="size-4" aria-hidden="true" /> Book a room</Link>;
}

/** A table of bookings with everything a guest may do to one. */
function Stays({ data, reload, onReported }: { data: Row[]; reload: () => void; onReported?: () => void }) {
  const [complaint, setComplaint] = useState<Row | null>(null);
  const [cancel, setCancel] = useState<{ booking: Row; quote: Row } | null>(null);
  const [change, setChange] = useState<Row | null>(null);
  const [review, setReview] = useState<Row | null>(null);
  const [error, setError] = useState("");
  const attempt = (work: () => Promise<unknown>) => {
    setError("");
    work().catch((e) => setError(e.message));
  };
  const pay = (r: Row) => attempt(async () => {
    const payment = await post(`my/bookings/${r.id}/pay/`);
    window.location.href = payment.checkout_url;
  });

  return (
    <div className="space-y-3">
      <ErrorNote message={error} />
      <Table data={data} columns={[
        { key: "reference" }, { key: "check_in" }, { key: "check_out" }, { key: "total" }, { key: "amount_paid", title: "Paid" },
        { key: "status", render: (r) => <Badge value={r.status} /> },
      ]} actions={(r) => (
        <>
          {PAYABLE.includes(r.status) && <Button size="sm" onClick={() => pay(r)}>Pay online</Button>}
          {CHANGEABLE.includes(r.status) && (
            <Button size="sm" variant="secondary" onClick={() => attempt(async () => {
              const rules = await api(`my/bookings/${r.id}/change-quote/`);
              if (!rules.allowed) throw new Error(rules.reason);
              setChange({ ...r, ...rules });
            })}>Change</Button>
          )}
          {CHANGEABLE.includes(r.status) && (
            <Button size="sm" variant="secondary" onClick={() => attempt(async () => setCancel({ booking: r, quote: await api(`my/bookings/${r.id}/cancel/`) }))}>Cancel</Button>
          )}
          {r.status === "checked_out" && <Button size="sm" variant="secondary" onClick={() => setReview(r)}>Review</Button>}
          <Button size="sm" variant="secondary" onClick={() => attempt(() => download(`my/bookings/${r.id}/invoice/`, `invoice-${r.reference}.pdf`))}>Invoice</Button>
          <Button size="sm" variant="ghost" onClick={() => setComplaint(r)}>Report a problem</Button>
        </>
      )} />
      <Modal title="Report a problem" open={!!complaint} onClose={() => setComplaint(null)}>
        {complaint && (
          <Form submit="Send" fields={[
            { name: "category", type: "select", required: true, options: categories },
            { name: "description", type: "textarea", required: true },
          ]} onSubmit={(v) => post("my/complaints/", { ...v, reservation: complaint.id }).then(() => (setComplaint(null), onReported?.()))} />
        )}
      </Modal>
      <Modal title="Change booking" open={!!change} onClose={() => setChange(null)}>
        {change && <ChangeBooking guest booking={change} onDone={() => (setChange(null), reload())} />}
      </Modal>
      <Modal title="Cancel booking" open={!!cancel} onClose={() => setCancel(null)}>
        {cancel && (
          <div className="space-y-3 text-sm">
            <p>Cancellation fee: <b>{cancel.quote.currency} {cancel.quote.fee}</b>. Refundable from what you paid: <b>{cancel.quote.currency} {cancel.quote.refundable}</b>. Refunds are made by the hotel.</p>
            <Button variant="danger" onClick={() => attempt(async () => {
              await post(`my/bookings/${cancel.booking.id}/cancel/`);
              setCancel(null);
              reload();
            })}>Yes, cancel {cancel.booking.reference}</Button>
          </div>
        )}
      </Modal>
      <Modal title="Review your stay" open={!!review} onClose={() => setReview(null)}>
        {review && (
          <Form submit="Send review" fields={[
            ...["overall", "cleanliness", "staff", "facilities", "location"].map((name) => ({ name, type: "select" as const, options: ["1", "2", "3", "4", "5"], required: true })),
            { name: "text", type: "textarea" as const },
          ]} onSubmit={(v) => post("my/reviews/", { ...v, reservation: review.id }).then(() => setReview(null))} />
        )}
      </Modal>
    </div>
  );
}

function Shortcut({ to, icon: Icon, title, text }: { to: string; icon: LucideIcon; title: string; text: string }) {
  return (
    <Link to={to} className="card group flex items-start gap-4 transition hover:-translate-y-0.5 hover:shadow-float">
      <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand"><Icon className="size-5" aria-hidden="true" /></span>
      <span>
        <span className="block font-semibold group-hover:text-brand">{title}</span>
        <span className="mt-0.5 block text-sm text-slate-500">{text}</span>
      </span>
    </Link>
  );
}

export function GuestHome() {
  const { me } = useAuth();
  const hotel = useData<Row>(`public/hotels/${me!.tenant}/`);
  const bookings = useData("my/bookings/");
  const receipts = useData("my/receipts/");
  const all = rows(bookings.data);
  const next = all.filter(upcoming).sort((a, b) => String(a.check_in).localeCompare(String(b.check_in)));
  const owed = next.reduce((sum, r) => sum + Math.max(0, Number(r.balance ?? 0)), 0);
  const first = (me!.full_name || "").split(" ")[0];
  const figure = (value: number | string) => (bookings.data ? value : "…");

  return (
    <>
      <PageHeader title={first ? `Welcome back, ${first}` : "Welcome back"} description={hotel.data ? `Your space at ${hotel.data.name}.` : "Your stays, payments and requests."}>
        <BookRoom />
      </PageHeader>
      <StatStrip>
        <Stat title="Upcoming stays" value={figure(next.length)} strong />
        <Stat title="Left to pay" value={figure(`${next[0]?.currency ?? hotel.data?.currency ?? ""} ${owed.toFixed(2)}`)} />
        <Stat title="All bookings" value={figure(all.length)} />
        <Stat title="Receipts" value={receipts.data ? rows(receipts.data).length : "…"} />
      </StatStrip>
      <section className="mt-8">
        <h2 className="section-title mb-3">Coming up</h2>
        <ErrorNote message={bookings.error} />
        {bookings.loading ? <Skeleton lines={4} />
          : next.length ? <Stays data={next} reload={bookings.reload} />
          : !bookings.error && <Empty title="No upcoming stays."><Link className="link" to={`/hotels/${me!.tenant}`}>Find a room</Link></Empty>}
      </section>
      <section className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Shortcuts">
        <Shortcut to="/app/my-bookings" icon={CalendarCheck} title="My bookings" text="Pay, change, cancel and review." />
        <Shortcut to="/app/my-receipts" icon={Receipt} title="Receipts" text="Download proof of payment." />
        <Shortcut to="/app/my-requests" icon={MessageSquare} title="Problems and requests" text="Tell the hotel and follow the reply." />
        <Shortcut to="/account" icon={UserRound} title="Profile and settings" text="Your picture, details and security." />
      </section>
    </>
  );
}

export function GuestBookings() {
  const bookings = useData("my/bookings/");
  return (
    <>
      <PageHeader title="My bookings" description="Every stay you have booked here."><BookRoom /></PageHeader>
      <ErrorNote message={bookings.error} />
      {bookings.loading ? <Skeleton /> : !bookings.error && <Stays data={rows(bookings.data)} reload={bookings.reload} />}
    </>
  );
}

export function GuestReceipts() {
  const receipts = useData("my/receipts/");
  const [error, setError] = useState("");
  return (
    <>
      <PageHeader title="Receipts" description="A receipt for each payment the hotel has recorded." />
      <ErrorNote message={error || receipts.error} />
      {receipts.loading ? <Skeleton /> : !receipts.error && (
        <Table data={rows(receipts.data)} columns={[{ key: "number" }, { key: "booking" }, { key: "amount" }, { key: "currency" }, { key: "created_at", title: "Date" }]}
          actions={(r) => <Button size="sm" variant="secondary" onClick={() => download(`my/receipts/${r.id}/`, `${r.number}.pdf`).catch((e) => setError(e.message))}>PDF</Button>} />
      )}
    </>
  );
}

export function GuestRequests() {
  const complaints = useData("my/complaints/");
  const bookings = useData("my/bookings/");
  const [open, setOpen] = useState(false);
  const stays = rows(bookings.data);
  return (
    <>
      <PageHeader title="Problems and requests" description="What you told the hotel, and what they answered.">
        {!!stays.length && <Button onClick={() => setOpen(true)}><MessageSquare className="size-4" aria-hidden="true" /> Report a problem</Button>}
      </PageHeader>
      <ErrorNote message={complaints.error} />
      {complaints.loading ? <Skeleton /> : !complaints.error && (
        <Table data={rows(complaints.data)} columns={[{ key: "category" }, { key: "description" }, { key: "status" }, { key: "response" }]} />
      )}
      <Modal title="Report a problem" open={open} onClose={() => setOpen(false)}>
        {open && (
          <Form submit="Send" fields={[
            { name: "reservation", label: "Booking", type: "select", required: true,
              options: stays.map((r) => ({ value: r.id, label: `${r.reference} (${r.check_in} to ${r.check_out})` })) },
            { name: "category", type: "select", required: true, options: categories },
            { name: "description", type: "textarea", required: true },
          ]} onSubmit={(v) => post("my/complaints/", v).then(() => (setOpen(false), complaints.reload()))} />
        )}
      </Modal>
    </>
  );
}
