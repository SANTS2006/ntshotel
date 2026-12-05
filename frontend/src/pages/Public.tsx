/** Pages for guests: hotel website, registration, booking, own bookings, payment return and the QR portal. */
import { MapPin, Phone, Star } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ChangeBooking } from "../components/ChangeBooking";
import { Badge, Button, ErrorNote, Form, Modal, Notice, Spinner, Table, useData } from "../components/ui";
import { bookable, BookingForm, Section, useHotel, usePageInfo } from "./HotelPages";

const Hero3D = lazy(() => import("../components/Hero3D"));
const today = () => new Date().toLocaleDateString("en-CA");

export function HotelSite() {
  const { slug, hotel: h, guest } = useHotel();
  const offers = useData<Row[]>(`public/hotels/${slug}/offers/`);
  const packages = useData<Row[]>(`public/hotels/${slug}/packages/`);
  const venues = useData<Row[]>(`public/hotels/${slug}/venues/`);
  const reviews = useData<Row>(`public/hotels/${slug}/reviews/`);
  const rooms = useData<Row[]>(`public/hotels/${slug}/rooms/`);
  const [search, setSearch] = useState<Row | null>(null);
  const result = useData<Row>(search ? `public/hotels/${slug}/availability/?${new URLSearchParams(search as Record<string, string>)}` : null);
  const [booking, setBooking] = useState<Row | null>(null);
  const [message, setMessage] = useState("");
  usePageInfo(h, "");

  const options = result.data ? bookable(result.data) : [];

  return (
    <>
      <div className="relative overflow-hidden bg-slate-900 text-white">
        <div className="absolute inset-0 opacity-60"><Suspense fallback={null}><Hero3D color={h.primary_color || "#0f766e"} /></Suspense></div>
        <div className="relative mx-auto max-w-5xl px-4 py-16">
          <h1 className="text-3xl font-bold md:text-5xl">{h.name}</h1>
          <p className="mt-2 max-w-xl text-slate-200">{h.description}</p>
          <p className="mt-3 flex flex-wrap gap-4 text-sm text-slate-300">
            <span className="flex items-center gap-1"><MapPin className="size-4" /> {[h.address, h.city, h.country].filter(Boolean).join(", ")}</span>
            {h.contact_phone && <a className="flex items-center gap-1" href={`tel:${h.contact_phone}`}><Phone className="size-4" /> {h.contact_phone}</a>}
            {h.whatsapp_number && <a className="underline" href={`https://wa.me/${h.whatsapp_number.replace(/\D/g, "")}`} target="_blank" rel="noreferrer">WhatsApp</a>}
          </p>
        </div>
      </div>

      <Section title="Check availability">
        <div className="card max-w-md">
          <Form submit="Search" onSubmit={async (v) => (setMessage(""), setSearch(v))} fields={[
            { name: "check_in", type: "date", required: true, default: today() },
            { name: "check_out", type: "date", required: true },
            { name: "adults", type: "number", required: true, default: 1 },
            { name: "children", type: "number", default: 0 },
            ...(rooms.data?.length ? [{ name: "category", type: "select" as const, label: "Room type", options: roomTypes(rooms.data) }] : []),
          ]} />
        </div>
        <div className="mt-4 space-y-2">
          <ErrorNote message={result.error} />
          {message && <Notice>{message} <Link className="underline" to={`/hotels/${slug}/my-bookings`}>View my bookings</Link></Notice>}
          {result.data && !options.length && <p className="text-sm text-slate-500">Nothing is free for those dates.</p>}
          {options.map((o) => (
            <div key={o.key} className="card flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="font-medium">{o.title}</p>
                <p className="text-sm text-slate-500">{o.nights} night(s) · {result.data!.currency} {o.stay_price} before taxes</p>
              </div>
              {guest ? <Button onClick={() => setBooking(o)}>Book</Button> : <Link className="text-sm text-brand underline" to={`/login?hotel=${slug}&next=/hotels/${slug}`}>Sign in to book</Link>}
            </div>
          ))}
        </div>
      </Section>

      {!!rooms.data?.length && (
        <Section title="Featured rooms">
          <div className="grid gap-3 sm:grid-cols-3">
            {rooms.data.slice(0, 3).map((r) => (
              <Link key={r.id} to={`/hotels/${slug}/rooms/${r.id}`} className="card block hover:bg-slate-50">
                {r.images[0] && <img src={r.images[0].url} loading="lazy" alt={r.images[0].caption || `${r.category} room ${r.number}`} className="mb-2 aspect-4/3 w-full rounded-lg object-cover" />}
                <p className="font-medium">{r.name || `${r.category}, room ${r.number}`}</p>
                <p className="text-sm text-slate-500">From {h.currency} {r.price_per_night} a night</p>
              </Link>
            ))}
          </div>
          <Link className="mt-3 inline-block text-sm text-brand underline" to={`/hotels/${slug}/rooms`}>See all rooms</Link>
        </Section>
      )}

      {!!packages.data?.length && (
        <Section title="Packages">
          <div className="grid gap-3 md:grid-cols-3">
            {packages.data.map((p) => (
              <div key={p.id} className="card">
                <p className="font-medium">{p.name}</p>
                <p className="text-sm text-slate-600">{p.description}</p>
                <p className="mt-2 text-sm">{h.currency} {p.price} per stay{Number(p.room_discount_percent) > 0 && `, ${p.room_discount_percent}% off rooms`}</p>
                {!!p.includes.length && <p className="text-xs text-slate-500">Includes {p.includes.join(", ")}</p>}
                <p className="text-xs text-slate-500">Minimum {p.min_nights} night(s)</p>
              </div>
            ))}
          </div>
        </Section>
      )}

      {!!offers.data?.length && (
        <Section title="Offers">
          <div className="grid gap-3 md:grid-cols-3">
            {offers.data.map((o) => (
              <div key={o.code} className="card">
                <p className="font-medium">{o.name}</p>
                <p className="text-sm text-slate-600">{o.description}</p>
                <p className="mt-2 text-sm">Code <b>{o.code}</b>: {o.kind === "percent" ? `${o.value}%` : `${h.currency} ${o.value}`} off, until {o.valid_to}</p>
              </div>
            ))}
          </div>
        </Section>
      )}

      {!!reviews.data?.reviews.length && (
        <Section title={`Guest reviews (${reviews.data.summary.count}, average ${reviews.data.summary.overall})`}>
          <div className="grid gap-3 md:grid-cols-2">
            {reviews.data.reviews.map((r: Row) => (
              <blockquote key={r.id} className="card">
                <p className="flex items-center gap-1 text-sm font-medium"><Star className="size-4 text-amber-500" /> {r.overall}/5 · {r.guest}</p>
                <p className="text-sm text-slate-600">{r.text}</p>
                {r.response && <p className="mt-2 border-l-2 border-brand pl-2 text-sm text-slate-500">{r.response}</p>}
              </blockquote>
            ))}
          </div>
        </Section>
      )}

      <Section title="Events and conferences">
        {!!venues.data?.length && <p className="mb-3 text-sm text-slate-600">{venues.data.map((v) => `${v.name} (up to ${v.capacity})`).join(" · ")}</p>}
        <EventInquiry slug={slug} venues={venues.data ?? []} />
      </Section>

      <Modal title={booking ? `Book ${booking.title}` : ""} open={!!booking} onClose={() => setBooking(null)}>
        {booking && <BookingForm slug={slug} option={booking} search={search!} onBooked={(m) => (setBooking(null), setSearch(null), setMessage(m))} />}
      </Modal>
    </>
  );
}

/** The hotel's room types, for the search box. */
function roomTypes(rooms: Row[]) {
  return [...new Map(rooms.map((r) => [r.category_id, { value: r.category_id, label: r.category }])).values()];
}

function EventInquiry({ slug, venues }: { slug: string; venues: Row[] }) {
  const [sent, setSent] = useState(false);
  if (sent) return <Notice>Thank you. The events team will be in touch.</Notice>;
  return (
    <div className="card max-w-md">
      <Form submit="Send inquiry" onSubmit={(v) => post(`public/hotels/${slug}/event-inquiries/`, v, false).then(() => setSent(true))} fields={[
        { name: "name", required: true },
        { name: "email", type: "email", required: true },
        { name: "phone", required: true },
        { name: "event_type", required: true },
        { name: "expected_date", type: "date", required: true },
        { name: "expected_guests", type: "number", required: true },
        ...(venues.length ? [{ name: "venue", type: "ref" as const, endpoint: `public/hotels/${slug}/venues/` }] : []),
        { name: "requirements", type: "textarea" },
      ]} />
    </div>
  );
}

export function MyBookings() {
  const { slug } = useParams();
  const { me, loading } = useAuth();
  const bookings = useData<Row[]>(me ? "my/bookings/" : null);
  const receipts = useData<Row[]>(me && !me.role ? "my/receipts/" : null);
  const complaints = useData<Row[]>(me && !me.role ? "my/complaints/" : null);
  const [complaint, setComplaint] = useState<Row | null>(null);
  const [cancel, setCancel] = useState<{ booking: Row; quote: Row } | null>(null);
  const [change, setChange] = useState<Row | null>(null);
  const [review, setReview] = useState<Row | null>(null);
  const [error, setError] = useState("");

  if (loading) return <Spinner />;
  if (!me || me.role || me.is_platform_admin)
    return <p className="p-6 text-sm">Please <Link className="text-brand underline" to={`/login?hotel=${slug}&next=/hotels/${slug}/my-bookings`}>sign in</Link> with your guest account.</p>;

  const attempt = (work: () => Promise<unknown>) => {
    setError("");
    work().catch((e) => setError(e.message));
  };
  const pay = (r: Row) => attempt(async () => {
    const payment = await post(`my/bookings/${r.id}/pay/`);
    window.location.href = payment.checkout_url;
  });

  return (
    <div className="mx-auto max-w-4xl p-4">
      <h1 className="mb-1 text-2xl font-semibold">My bookings</h1>
      <p className="mb-4 text-sm"><Link className="text-brand underline" to={`/hotels/${slug}`}>Back to the hotel</Link></p>
      <ErrorNote message={error || bookings.error} />
      {bookings.loading ? <Spinner /> : (
        <Table data={rows(bookings.data)} columns={[
          { key: "reference" }, { key: "check_in" }, { key: "check_out" }, { key: "total" }, { key: "amount_paid", title: "Paid" },
          { key: "status", render: (r) => <Badge value={r.status} /> },
        ]} actions={(r) => (
          <>
            {["pending", "awaiting_payment", "partially_paid"].includes(r.status) && <Button onClick={() => pay(r)}>Pay online</Button>}
            {["pending", "awaiting_payment", "confirmed", "partially_paid"].includes(r.status) && (
              <Button variant="secondary" onClick={() => attempt(async () => {
                const rules = await api(`my/bookings/${r.id}/change-quote/`);
                if (!rules.allowed) throw new Error(rules.reason);
                setChange({ ...r, ...rules });
              })}>Change</Button>
            )}
            {["pending", "awaiting_payment", "confirmed", "partially_paid"].includes(r.status) && (
              <Button variant="secondary" onClick={() => attempt(async () => setCancel({ booking: r, quote: await api(`my/bookings/${r.id}/cancel/`) }))}>Cancel</Button>
            )}
            {r.status === "checked_out" && <Button variant="secondary" onClick={() => setReview(r)}>Review</Button>}
            <Button variant="secondary" onClick={() => attempt(() => download(`my/bookings/${r.id}/invoice/`, `invoice-${r.reference}.pdf`))}>Invoice</Button>
            <Button variant="secondary" onClick={() => setComplaint(r)}>Report a problem</Button>
          </>
        )} />
      )}
      {!!receipts.data?.length && (
        <section className="mt-6">
          <h2 className="mb-2 font-semibold">Receipts</h2>
          <Table data={receipts.data} columns={[{ key: "number" }, { key: "booking" }, { key: "amount" }, { key: "currency" }, { key: "created_at", title: "Date" }]}
            actions={(r) => <Button variant="secondary" onClick={() => attempt(() => download(`my/receipts/${r.id}/`, `${r.number}.pdf`))}>PDF</Button>} />
        </section>
      )}
      {!!complaints.data?.length && (
        <section className="mt-6">
          <h2 className="mb-2 font-semibold">Problems you reported</h2>
          <Table data={complaints.data} columns={[{ key: "category" }, { key: "description" }, { key: "status" }, { key: "response" }]} />
        </section>
      )}
      <Modal title="Report a problem" open={!!complaint} onClose={() => setComplaint(null)}>
        {complaint && (
          <Form submit="Send" fields={[
            { name: "category", type: "select", required: true, options: ["room", "service", "staff", "billing", "noise", "other"] },
            { name: "description", type: "textarea", required: true },
          ]} onSubmit={(v) => post("my/complaints/", { ...v, reservation: complaint.id }).then(() => (setComplaint(null), complaints.reload()))} />
        )}
      </Modal>
      <Modal title="Change booking" open={!!change} onClose={() => setChange(null)}>
        {change && <ChangeBooking guest booking={change} onDone={() => (setChange(null), bookings.reload())} />}
      </Modal>
      <Modal title="Cancel booking" open={!!cancel} onClose={() => setCancel(null)}>
        {cancel && (
          <div className="space-y-3 text-sm">
            <p>Cancellation fee: <b>{cancel.quote.currency} {cancel.quote.fee}</b>. Refundable from what you paid: <b>{cancel.quote.currency} {cancel.quote.refundable}</b>. Refunds are made by the hotel.</p>
            <Button variant="danger" onClick={() => attempt(async () => {
              await post(`my/bookings/${cancel.booking.id}/cancel/`);
              setCancel(null);
              bookings.reload();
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

/** Monime sends the browser here. The booking status shown by the server is the only truth. */
export function PaymentReturn() {
  const { slug, reference } = useParams();
  const [params] = useSearchParams();
  return (
    <div className="mx-auto max-w-md p-6">
      <div className="card space-y-2 text-sm">
        <h1 className="text-lg font-semibold">{params.get("state") === "cancelled" ? "Payment not completed" : "Payment is being confirmed"}</h1>
        <p>Reference {reference}. Your booking updates once the payment provider confirms it.</p>
        <Link className="text-brand underline" to={`/hotels/${slug}/my-bookings`}>Check my bookings</Link>
      </div>
    </div>
  );
}

export function QrPortal() {
  const { token } = useParams();
  const { data, error } = useData<Row>(`public/qr/${token}/`);
  const [sent, setSent] = useState<Row | null>(null);
  const status = useData<Row>(sent ? `public/qr/${token}/requests/${sent.id}/` : null);
  if (!data) return error ? <div className="p-6"><ErrorNote message="This code is not valid." /></div> : <Spinner />;
  return (
    <div className="mx-auto max-w-md p-4" style={{ "--brand": data.hotel.primary_color || "#0f766e" } as React.CSSProperties}>
      <h1 className="text-xl font-semibold">{data.hotel.name}</h1>
      <p className="mb-4 text-sm text-slate-600">{data.branch} · {data.room_number ? `Room ${data.room_number}` : data.label}</p>
      {sent ? (
        <div className="card space-y-2 text-sm">
          <Notice>Request sent.</Notice>
          <p>Status: <Badge value={status.data?.status ?? sent.status} /></p>
          <Button variant="secondary" onClick={status.reload}>Refresh status</Button>
          <Button onClick={() => setSent(null)}>New request</Button>
        </div>
      ) : (
        <div className="card">
          <Form submit="Send request" onSubmit={async (v) => {
            const { service, quantity, ...rest } = v;
            setSent(await post(`public/qr/${token}/requests/`, { ...rest, items: service ? [{ service, quantity: Number(quantity || 1) }] : [] }, false));
          }} fields={[
            { name: "kind", type: "select", required: true, options: ["order", "housekeeping", "maintenance", "amenity", "reception", "transport", "special"] },
            { name: "notes", type: "textarea" },
            ...(data.services.length ? [
              { name: "service", type: "select" as const, options: data.services.map((s: Row) => ({ value: s.id, label: `${s.name} (${data.currency} ${s.price})` })) },
              { name: "quantity", type: "number" as const },
              { name: "booking_reference", help: "Needed to order paid services to your room." },
            ] : []),
          ]} />
        </div>
      )}
      {data.hotel.phone && <p className="mt-4 text-sm">Call reception: <a className="text-brand underline" href={`tel:${data.hotel.phone}`}>{data.hotel.phone}</a></p>}
    </div>
  );
}
