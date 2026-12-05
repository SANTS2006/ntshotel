/** Pages for guests: hotel website, registration, booking, own bookings, payment return and the QR portal. */
import { ArrowRight, MapPin, Phone, Star } from "lucide-react";
import { lazy, Suspense, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, download, post, rows, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { BrandLogo } from "../components/Brand";
import { ChangeBooking } from "../components/ChangeBooking";
import { Badge, Button, ErrorNote, Form, Modal, Notice, Spinner, Table, buttonClass, useData } from "../components/ui";
import { bookable, BookingForm, Section, useHotel, usePageInfo } from "./HotelPages";

const Hero3D = lazy(() => import("../components/Hero3D"));
const today = () => new Date().toLocaleDateString("en-CA");

/** Arrival, departure and guests in one bar, over the foot of the picture. */
function SearchBar({ rooms, onSearch }: { rooms: Row[]; onSearch: (search: Row) => void }) {
  const [v, setV] = useState({ check_in: today(), check_out: "", adults: "1", children: "0", category: "" });
  const set = (name: string) => (e: { target: { value: string } }) => setV({ ...v, [name]: e.target.value });
  const send = (e: FormEvent) => {
    e.preventDefault();
    onSearch(Object.fromEntries(Object.entries(v).filter(([, x]) => x !== "")));
  };
  const cell = "block min-w-0 px-4 py-2.5 text-xs font-semibold uppercase tracking-[0.12em] text-stone-500";
  const control = "mt-1 block w-full bg-transparent text-sm font-medium normal-case tracking-normal text-ink outline-none focus-visible:outline-2";
  return (
    <form onSubmit={send} aria-label="Check availability"
      className="grid grid-cols-2 divide-sand overflow-hidden rounded-xl border border-sand bg-white shadow-float md:flex md:items-stretch md:divide-x">
      <label className={`${cell} md:flex-1`}>Arrival<input type="date" required className={control} value={v.check_in} onChange={set("check_in")} /></label>
      <label className={`${cell} md:flex-1`}>Departure<input type="date" required min={v.check_in} className={control} value={v.check_out} onChange={set("check_out")} /></label>
      <label className={`${cell} md:w-24`}>Adults<input type="number" placeholder="Enter your adults" required min={1} className={control} value={v.adults} onChange={set("adults")} /></label>
      <label className={`${cell} md:w-24`}>Children<input type="number" placeholder="Enter your children" min={0} className={control} value={v.children} onChange={set("children")} /></label>
      {!!rooms.length && (
        <label className={`${cell} col-span-2 md:flex-1`}>Room type
          <select className={control} value={v.category} onChange={set("category")}>
            <option value="">Any</option>
            {roomTypes(rooms).map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
          </select>
        </label>
      )}
      <button type="submit" className="col-span-2 min-h-14 bg-brand px-8 text-xs font-semibold uppercase tracking-[0.16em] text-white transition hover:brightness-110">Search</button>
    </form>
  );
}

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
  const picture = rooms.data?.find((r) => r.images[0])?.images[0];
  const place = [h.address, h.city, h.country].filter(Boolean).join(", ");

  return (
    <>
      <div className={`relative isolate overflow-hidden ${picture ? "" : "bg-ink text-white"}`}>
        {picture ? (
          <>
            <img src={picture.url} alt={picture.caption || `A room at ${h.name}`} className="absolute inset-0 -z-20 size-full object-cover" />
            <div aria-hidden="true" className="absolute inset-0 -z-10 bg-linear-to-r from-ivory via-ivory/85 to-ivory/10 max-md:via-ivory/90 max-md:to-ivory/60" />
          </>
        ) : (
          <div className="absolute inset-0 -z-10 opacity-50"><Suspense fallback={null}><Hero3D color={h.primary_color || "#0f766e"} /></Suspense></div>
        )}
        <div className="mx-auto flex min-h-[26rem] max-w-6xl flex-col justify-center px-5 pb-24 pt-14 md:min-h-[34rem]">
          <h1 className="display max-w-2xl text-5xl leading-[1.05] md:text-7xl">{h.name}</h1>
          <span aria-hidden="true" className="mt-6 block h-px w-28 bg-current opacity-60" />
          {h.description && <p className="mt-5 max-w-lg text-base leading-relaxed opacity-90">{h.description}</p>}
          <p className="mt-5 flex flex-wrap gap-x-5 gap-y-2 text-sm opacity-80">
            {place && <span className="flex items-center gap-1.5"><MapPin className="size-4" aria-hidden="true" /> {place}</span>}
            {h.contact_phone && <a className="flex items-center gap-1.5 hover:underline" href={`tel:${h.contact_phone}`}><Phone className="size-4" aria-hidden="true" /> {h.contact_phone}</a>}
            {h.whatsapp_number && <a className="underline" href={`https://wa.me/${h.whatsapp_number.replace(/\D/g, "")}`} target="_blank" rel="noreferrer">WhatsApp</a>}
          </p>
        </div>
      </div>

      <div className="relative z-10 mx-auto -mt-12 max-w-6xl px-5">
        <SearchBar rooms={rooms.data ?? []} onSearch={(v) => (setMessage(""), setSearch(v))} />
        <div className="mt-4 space-y-2" aria-live="polite">
          <ErrorNote message={result.error} />
          {message && <Notice>{message} <Link className="underline" to={`/hotels/${slug}/my-bookings`}>View my bookings</Link></Notice>}
          {result.loading && <Spinner />}
          {result.data && !options.length && <p className="text-sm text-stone-600">Nothing is free for those dates.</p>}
          {options.map((o) => (
            <div key={o.key} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-sand bg-white p-4">
              <div>
                <p className="display text-lg">{o.title}</p>
                <p className="text-sm text-stone-500">{o.nights} night(s) · {result.data!.currency} {o.stay_price} before taxes</p>
              </div>
              {guest ? <Button onClick={() => setBooking(o)}>Book</Button> : <Link className={buttonClass("secondary")} to={`/login?hotel=${slug}&next=/hotels/${slug}`}>Sign in to book</Link>}
            </div>
          ))}
        </div>
      </div>

      {!!rooms.data?.length && (
        <Section eyebrow="Stay" title="Featured rooms">
          <div className="space-y-6">
            {rooms.data.slice(0, 3).map((r, i) => (
              <article key={r.id} className="group grid overflow-hidden rounded-xl border border-sand bg-white md:grid-cols-2">
                {r.images[0]
                  ? <div className={`overflow-hidden ${i % 2 ? "md:order-last" : ""}`}><img src={r.images[0].url} loading="lazy" alt={r.images[0].caption || `${r.category} room ${r.number}`} className="aspect-4/3 size-full object-cover transition duration-700 group-hover:scale-[1.03]" /></div>
                  : <div aria-hidden="true" className={`display flex min-h-52 items-center justify-center bg-sand/60 text-3xl text-stone-400 ${i % 2 ? "md:order-last" : ""}`}>{r.category}</div>}
                <div className="flex flex-col justify-center p-7 md:p-10">
                  <p className="eyebrow">{r.category}</p>
                  <h3 className="display mt-2 text-3xl">{r.name || `${r.category}, room ${r.number}`}</h3>
                  <span aria-hidden="true" className="mt-4 block h-px w-8 bg-gold" />
                  {r.description && <p className="mt-4 line-clamp-4 text-sm leading-relaxed text-stone-600">{r.description}</p>}
                  <p className="mt-4 text-sm text-stone-500">From {h.currency} {r.price_per_night} a night</p>
                  <Link className="link mt-5 inline-flex items-center gap-2 self-start text-sm" to={`/hotels/${slug}/rooms/${r.id}`}>View and book <ArrowRight className="size-4" aria-hidden="true" /></Link>
                </div>
              </article>
            ))}
          </div>
          <Link className="link mt-6 inline-block text-sm" to={`/hotels/${slug}/rooms`}>See all rooms</Link>
        </Section>
      )}

      {!!packages.data?.length && (
        <Section eyebrow="Together" title="Packages">
          <div className="grid gap-x-8 gap-y-6 md:grid-cols-3">
            {packages.data.map((p) => (
              <div key={p.id} className="border-t border-ink/20 pt-5">
                <h3 className="display text-2xl">{p.name}</h3>
                <p className="mt-2 text-sm text-stone-600">{p.description}</p>
                <p className="mt-3 text-sm font-medium">{h.currency} {p.price} per stay{Number(p.room_discount_percent) > 0 && `, ${p.room_discount_percent}% off rooms`}</p>
                {!!p.includes.length && <p className="mt-1 text-xs text-stone-500">Includes {p.includes.join(", ")}</p>}
                <p className="text-xs text-stone-500">Minimum {p.min_nights} night(s)</p>
              </div>
            ))}
          </div>
        </Section>
      )}

      {!!offers.data?.length && (
        <Section eyebrow="Save" title="Offers">
          <div className="grid gap-4 md:grid-cols-3">
            {offers.data.map((o) => (
              <div key={o.code} className="rounded-xl border border-gold/50 bg-white p-6">
                <h3 className="display text-xl">{o.name}</h3>
                <p className="mt-1 text-sm text-stone-600">{o.description}</p>
                <p className="mt-4 text-sm">Code <b className="rounded border border-dashed border-gold px-1.5 py-0.5 font-mono">{o.code}</b>: {o.kind === "percent" ? `${o.value}%` : `${h.currency} ${o.value}`} off, until {o.valid_to}</p>
              </div>
            ))}
          </div>
        </Section>
      )}

      {!!reviews.data?.reviews.length && (
        <Section eyebrow="Guests say" title={`Guest reviews (${reviews.data.summary.count}, average ${reviews.data.summary.overall})`}>
          <div className="grid gap-8 md:grid-cols-2">
            {reviews.data.reviews.map((r: Row) => (
              <blockquote key={r.id} className="border-t border-ink/20 pt-5">
                <p className="display text-xl leading-snug">{r.text}</p>
                <p className="mt-3 flex items-center gap-1.5 text-sm text-stone-500"><Star className="size-4 fill-gold text-gold" aria-hidden="true" /> {r.overall}/5 · {r.guest}</p>
                {r.response && <p className="mt-3 border-l-2 border-brand pl-3 text-sm text-stone-500">{r.response}</p>}
              </blockquote>
            ))}
          </div>
        </Section>
      )}

      <Section eyebrow="Gather" title="Events and conferences">
        {!!venues.data?.length && <p className="mb-4 text-sm text-stone-600">{venues.data.map((v) => `${v.name} (up to ${v.capacity})`).join(" · ")}</p>}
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
    <div className="card max-w-2xl">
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
    return (
      <main className="flex min-h-screen items-center justify-center bg-ivory p-4">
        <div className="panel w-full max-w-md p-8 text-center">
          <h1 className="display text-3xl">My bookings</h1>
          <p className="mt-3 text-sm text-stone-600">Please <Link className="link" to={`/login?hotel=${slug}&next=/hotels/${slug}/my-bookings`}>sign in</Link> with your guest account.</p>
          <p className="mt-6 text-sm"><Link className="link" to={`/hotels/${slug}`}>Back to the hotel</Link></p>
        </div>
      </main>
    );

  const attempt = (work: () => Promise<unknown>) => {
    setError("");
    work().catch((e) => setError(e.message));
  };
  const pay = (r: Row) => attempt(async () => {
    const payment = await post(`my/bookings/${r.id}/pay/`);
    window.location.href = payment.checkout_url;
  });

  return (
    <div className="mx-auto max-w-6xl px-4 py-10">
      <p className="mb-2 text-sm"><Link className="link" to={`/hotels/${slug}`}>Back to the hotel</Link></p>
      <h1 className="display mb-6 text-4xl">My bookings</h1>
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
        <section className="mt-8">
          <h2 className="section-title mb-3">Receipts</h2>
          <Table data={receipts.data} columns={[{ key: "number" }, { key: "booking" }, { key: "amount" }, { key: "currency" }, { key: "created_at", title: "Date" }]}
            actions={(r) => <Button variant="secondary" onClick={() => attempt(() => download(`my/receipts/${r.id}/`, `${r.number}.pdf`))}>PDF</Button>} />
        </section>
      )}
      {!!complaints.data?.length && (
        <section className="mt-8">
          <h2 className="section-title mb-3">Problems you reported</h2>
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
    <div className="mx-auto flex min-h-screen max-w-md flex-col items-center justify-center p-6 text-center">
      <BrandLogo className="mb-6 size-14" />
      <div className="card w-full space-y-3 text-sm">
        <h1 className="text-lg font-semibold">{params.get("state") === "cancelled" ? "Payment not completed" : "Payment is being confirmed"}</h1>
        <p>Reference {reference}. Your booking updates once the payment provider confirms it.</p>
        <Link className="link" to={`/hotels/${slug}/my-bookings`}>Check my bookings</Link>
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
    <div className="mx-auto min-h-screen max-w-md px-4 py-8" style={{ "--brand": data.hotel.primary_color || "#0f766e" } as React.CSSProperties}>
      <header className="mb-5 border-b border-line pb-4">
        <p className="eyebrow !text-brand">Guest services</p>
        <h1 className="display mt-1 text-3xl">{data.hotel.name}</h1>
        <p className="mt-1 text-sm text-slate-600">{data.branch} · {data.room_number ? `Room ${data.room_number}` : data.label}</p>
      </header>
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
      {data.hotel.phone && <p className="mt-4 text-sm">Call reception: <a className="link" href={`tel:${data.hotel.phone}`}>{data.hotel.phone}</a></p>}
    </div>
  );
}
