/** A hotel's public website: the frame around every page, and the pages beside the home page. */
import { Menu as MenuIcon, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useOutletContext, useParams } from "react-router-dom";
import { post, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Form, Modal, Notice, Spinner, buttonClass, useData } from "../components/ui";
import { useHotelBrand, BrandLogo } from "../components/Brand";
import { GoogleButton } from "../components/GoogleButton";
import { Reveal, ScrollProgress, Tilt } from "../components/Motion";
import { setPage } from "../lib/seo";
import { ProfileMenu } from "../components/ProfileMenu";
import { ContactForm, FeedbackButton, WhatsAppLink } from "../components/SiteForms";
import { ThemeToggle } from "../components/ThemeToggle";
import { WhatsAppButton } from "./Platform";

const today = () => new Date().toLocaleDateString("en-CA");

export type HotelContext = { slug: string; hotel: Row; guest: boolean };
export const useHotel = () => useOutletContext<HotelContext>();

const POLICIES: Record<string, { key: string; title: string }> = {
  privacy: { key: "privacy_policy", title: "Privacy Policy" },
  terms: { key: "terms", title: "Terms and Conditions" },
  booking: { key: "booking_policy", title: "Booking Policy" },
  cancellation: { key: "cancellation", title: "Cancellation and Refund Policy" },
  "check-in": { key: "checkin_policy", title: "Check-in and Check-out Policy" },
  rules: { key: "guest_rules", title: "Guest Rules and Regulations" },
};

export function usePageInfo(hotel: Row, title: string, description?: string, image?: string) {
  useEffect(() => {
    setPage({
      title: title ? `${title} · ${hotel.name}` : hotel.name,
      description: description || hotel.description || [hotel.name, hotel.city].filter(Boolean).join(", "),
      image: image || hotel.logo,
      jsonLd: {
        "@type": "Hotel", name: hotel.name, image: image || hotel.logo || undefined, description: hotel.description || undefined, telephone: hotel.contact_phone || undefined,
        email: hotel.contact_email || undefined, url: `${window.location.origin}/hotels/${hotel.slug}`,
        address: { "@type": "PostalAddress", streetAddress: hotel.address || undefined, addressLocality: hotel.city || undefined, addressCountry: hotel.country || undefined },
      },
    });
  }, [hotel, title, description, image]);
}

/** Register, then enter the emailed code. */
function Register({ slug, onDone }: { slug: string; onDone: () => void }) {
  const [email, setEmail] = useState("");
  if (email)
    return (
      <>
        <p className="mb-3 text-sm text-slate-600">If {email} can be registered, a code is on its way. Enter it below.</p>
        <Form submit="Verify email" fields={[{ name: "code", required: true }]}
          onSubmit={(v) => post("auth/verify-email/", { tenant: slug, email, code: v.code }, false).then(onDone)} />
        <Button variant="secondary" className="mt-2" onClick={() => post("auth/resend-code/", { tenant: slug, email }, false)}>Send a new code</Button>
      </>
    );
  return (
    <>
      <p className="mb-3 text-sm text-slate-600">
        Read the <Link className="link" target="_blank" to={`/hotels/${slug}/policies/terms`}>Terms and Conditions</Link> and{" "}
        <Link className="link" target="_blank" to={`/hotels/${slug}/policies/privacy`}>Privacy Policy</Link>.
      </p>
      <Form submit="Create account" fields={[
        { name: "full_name", required: true },
        { name: "email", type: "email", required: true },
        { name: "phone" },
        { name: "password", type: "password", required: true },
        { name: "accept_terms", type: "checkbox", label: "I accept the Terms and Conditions and Privacy Policy" },
      ]} onSubmit={(v) => post(`public/hotels/${slug}/register/`, { accept_terms: false, ...v }, false).then(() => setEmail(v.email))} />
      <GoogleButton tenant={slug} onDone={onDone} />
    </>
  );
}

export function HotelShell() {
  const { slug = "" } = useParams();
  const { me } = useAuth();
  const hotel = useData<Row>(`public/hotels/${slug}/`);
  useHotelBrand(slug);
  const [registering, setRegistering] = useState(false);
  const [menu, setMenu] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => setMenu(false), [pathname]);

  if (!hotel.data) return hotel.error ? <div className="p-6"><ErrorNote message="This hotel was not found." /></div> : <Spinner />;
  const h = hotel.data;
  const guest = !!me && me.tenant === slug && !me.role;
  const base = `/hotels/${slug}`;
  const tab = ({ isActive }: { isActive: boolean }) =>
    `border-b py-1 uppercase tracking-[0.14em] transition ${isActive ? "border-brand text-ink" : "border-transparent text-stone-600 hover:text-ink"}`;
  const pages = [["", "Home"], ["/rooms", "Rooms"], ["/about", "About"], ["/gallery", "Gallery"], ["/faq", "Questions"], ["/contact", "Contact"]];

  return (
    <div className="flex min-h-screen flex-col bg-ivory">
      <header className="sticky top-0 z-30 border-b border-sand bg-ivory/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-8 px-5">
          <Link to={base} className="flex min-h-18 min-w-0 flex-1 items-center gap-3 lg:flex-none">
            <BrandLogo className="size-9" />
            <span className="truncate text-sm font-medium uppercase tracking-[0.28em]">{h.name}</span>
          </Link>
          <button type="button" className="rounded-lg p-2 lg:hidden" aria-label={menu ? "Close menu" : "Open menu"} aria-expanded={menu} onClick={() => setMenu(!menu)}>
            {menu ? <X className="size-5" /> : <MenuIcon className="size-5" />}
          </button>
          <nav aria-label="Hotel" className={`${menu ? "flex" : "hidden"} order-last w-full flex-col items-start gap-3 pb-4 text-xs lg:order-none lg:flex lg:w-auto lg:flex-1 lg:flex-row lg:justify-end lg:gap-7 lg:pb-0`}>
            {pages.map(([path, text]) => <NavLink key={text} to={`${base}${path}`} end={path === ""} className={tab}>{text}</NavLink>)}
          </nav>
          <div className={`${menu ? "flex" : "hidden"} order-last w-full flex-wrap items-center gap-4 pb-4 text-sm lg:order-none lg:flex lg:w-auto lg:pb-0`}>
            <ThemeToggle />
            {me && (me.tenant === slug || me.is_platform_admin) ? (
              <>
                <Link className={buttonClass("primary", "sm")} to="/app">{me.role || me.is_platform_admin ? "Open system" : "My space"}</Link>
                <ProfileMenu />
              </>
            ) : (
              <>
                <Link className="link" to={`/login?hotel=${slug}`}>Sign in</Link>
                <Button size="sm" className="uppercase tracking-[0.12em]" onClick={() => setRegistering(true)}>Register</Button>
              </>
            )}
          </div>
        </div>
      </header>
      <ScrollProgress />
      <main className="flex-1">
        <Outlet context={{ slug, hotel: h, guest } satisfies HotelContext} />
      </main>
      <footer className="mt-16 bg-navy px-5 py-10 text-sm text-slate-400">
        <div className="mx-auto max-w-6xl">
          <p className="text-sm font-medium uppercase tracking-[0.28em] text-white">{h.name}</p>
          <p className="mt-2">{[h.address, h.city, h.country].filter(Boolean).join(", ")}</p>
          <div className="mt-6 flex flex-wrap gap-x-5 gap-y-2 border-t border-white/10 pt-5">
            {Object.entries(POLICIES).map(([path, p]) => <Link key={path} className="hover:text-white hover:underline" to={`${base}/policies/${path}`}>{p.title}</Link>)}
            <FeedbackButton base={`public/hotels/${slug}`} who={h.name} />
          </div>
        </div>
      </footer>
      <WhatsAppButton number={h.whatsapp_number} />
      <Modal title="Create your account" open={registering} onClose={() => setRegistering(false)}>
        <Register slug={slug} onDone={() => (window.location.href = `/login?hotel=${slug}`)} />
      </Modal>
    </div>
  );
}

export function Section({ title, eyebrow, children }: { title: string; eyebrow?: string; children: ReactNode }) {
  return (
    <section className="mx-auto max-w-6xl px-5 py-10 lg:py-14">
      <Reveal>
        {eyebrow && <p className="eyebrow !text-brand">{eyebrow}</p>}
        <h2 className="display mb-6 mt-1 text-3xl md:text-4xl">{title}</h2>
      </Reveal>
      {children}
    </section>
  );
}

const Text = ({ children }: { children: string }) => <p className="max-w-2xl whitespace-pre-line text-base leading-relaxed text-stone-700">{children}</p>;
const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);
const Nothing = ({ what }: { what: string }) => <p className="text-sm text-slate-500">{what}</p>;

/** The hotel's written content, or what to show while it loads. */
function useWebsite(slug: string, render: (content: Row) => ReactNode) {
  const { data, error } = useData<Row>(`public/hotels/${slug}/website/`);
  if (data) return render(data);
  return <div className="p-6">{error ? <ErrorNote message={error} /> : <Spinner />}</div>;
}

export function About() {
  const { slug, hotel } = useHotel();
  usePageInfo(hotel, "About us");
  return useWebsite(slug, (c) => (
    <>
      <Section title={`About ${hotel.name}`}>{hotel.description ? <Text>{hotel.description}</Text> : <Nothing what="No description yet." />}</Section>
      {c.history && <Section title="Our history"><Text>{c.history}</Text></Section>}
      {c.mission && <Section title="Our mission"><Text>{c.mission}</Text></Section>}
      {c.vision && <Section title="Our vision"><Text>{c.vision}</Text></Section>}
      {c.management && <Section title="Management"><Text>{c.management}</Text></Section>}
      {c.highlights && <Section title="Highlights"><ul className="list-disc pl-5 text-slate-700">{lines(c.highlights).map((l) => <li key={l}>{l}</li>)}</ul></Section>}
      {c.facilities && <Section title="Facilities"><ul className="list-disc pl-5 text-slate-700">{lines(c.facilities).map((l) => <li key={l}>{l}</li>)}</ul></Section>}
      {c.restaurant && c.dining && <Section title="Restaurant and dining"><Text>{c.dining}</Text></Section>}
      {!!c.services.length && (
        <Section title="Services">
          <div className="grid gap-3 md:grid-cols-3">
            {c.services.map((s: Row) => (
              <div key={s.name} className="card">
                <p className="font-medium">{s.name}</p>
                <p className="text-sm text-slate-600">{s.description}</p>
                {Number(s.price) > 0 && <p className="text-sm">{hotel.currency} {s.price}</p>}
              </div>
            ))}
          </div>
        </Section>
      )}
    </>
  ));
}

export function Gallery() {
  const { slug, hotel } = useHotel();
  usePageInfo(hotel, "Gallery");
  return useWebsite(slug, (c) => (
    <Section title="Gallery">
      {!c.photos.length && <Nothing what="No photos yet." />}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {c.photos.map((p: Row, i: number) => (
          <figure key={`${p.url}-${i}`}>
            <a href={p.url} target="_blank" rel="noreferrer"><img src={p.url} loading="lazy" alt={p.caption || `${hotel.name} photo ${i + 1}`} className="aspect-4/3 w-full rounded-xl object-cover" /></a>
            {p.caption && <figcaption className="mt-1 text-sm text-slate-500">{p.caption}</figcaption>}
          </figure>
        ))}
      </div>
    </Section>
  ));
}

/** Blocks separated by a blank line: the first line is the question. */
export const parseFaqs = (text: string) =>
  text.split(/\n\s*\n/).map((block) => lines(block)).filter((b) => b.length > 1).map(([question, ...answer]) => ({ question, answer: answer.join("\n") }));

export function Faq() {
  const { slug, hotel } = useHotel();
  usePageInfo(hotel, "Frequently asked questions");
  return useWebsite(slug, (c) => (
    <Section title="Frequently asked questions">
      {!parseFaqs(c.faqs).length && <Nothing what="No questions have been published yet." />}
      <div className="max-w-2xl space-y-2">
        {parseFaqs(c.faqs).map((f) => (
          <details key={f.question} className="card">
            <summary className="cursor-pointer font-medium">{f.question}</summary>
            <p className="mt-2 whitespace-pre-line text-sm text-slate-600">{f.answer}</p>
          </details>
        ))}
      </div>
    </Section>
  ));
}

export function Contact() {
  const { slug, hotel } = useHotel();
  usePageInfo(hotel, "Contact and directions");
  const place = [hotel.address, hotel.city, hotel.country].filter(Boolean).join(", ");
  return useWebsite(slug, (c) => (
    <Section title="Contact and location">
      <div className="grid items-start gap-6 lg:grid-cols-2">
      <div className="card space-y-3 text-sm">
        {place && <p>{place}</p>}
        {hotel.contact_phone && <p>Phone: <a className="link" href={`tel:${hotel.contact_phone}`}>{hotel.contact_phone}</a></p>}
        {hotel.contact_email && <p>Email: <a className="link" href={`mailto:${hotel.contact_email}`}>{hotel.contact_email}</a></p>}
        {place && <p><a className="link" target="_blank" rel="noreferrer" href={`https://www.openstreetmap.org/search?query=${encodeURIComponent(place)}`}>Find it on a map</a></p>}
        {c.directions && <p className="whitespace-pre-line text-slate-700">{c.directions}</p>}
        <WhatsAppLink number={hotel.whatsapp_number} text={`Hello ${hotel.name}`} />
      </div>
      <div className="card">
        <h3 className="mb-3 text-lg font-bold">Send us a message</h3>
        <ContactForm base={`public/hotels/${slug}`} who={hotel.name} privacy={`/hotels/${slug}/policies/privacy`} />
      </div>
      </div>
    </Section>
  ));
}

function cancellationText(c: Row) {
  const p = c.cancellation;
  return `Cancel at least ${p.free_days} day(s) before arrival at no charge. Later cancellations are charged ${Number(p.fee_percent)}% of the booking, ` +
    `and a no-show is charged ${Number(p.no_show_fee_percent)}%.`;
}

export function Policy() {
  const { slug, hotel } = useHotel();
  const { policy = "" } = useParams();
  const page = POLICIES[policy];
  usePageInfo(hotel, page?.title ?? "Policy");
  return useWebsite(slug, (c) => {
    if (!page) return <Section title="Page not found"><Nothing what="There is no such policy." /></Section>;
    const text: string = page.key === "cancellation" ? "" : c[page.key];
    return (
      <Section title={page.title}>
        {page.key === "cancellation" && <Text>{cancellationText(c)}</Text>}
        {page.key === "checkin_policy" && <p className="mb-2 text-slate-700">Check-out is by {c.check_out_time}.</p>}
        {text ? <Text>{text}</Text> : !["cancellation", "checkin_policy"].includes(page.key) && <Nothing what={`${hotel.name} has not published this yet. Please contact the hotel.`} />}
      </Section>
    );
  });
}

// ------------------------------------------------------------------ rooms
function RoomCard({ room, base, currency }: { room: Row; base: string; currency: string }) {
  return (
    <Tilt><article className="group flex h-full flex-col overflow-hidden rounded-xl border border-sand bg-surface shadow-sm transition-shadow hover:shadow-float">
      {room.images[0]
        ? <div className="overflow-hidden"><img src={room.images[0].url} loading="lazy" alt={room.images[0].caption || `${room.category} room ${room.number}`} className="aspect-4/3 w-full object-cover transition duration-500 group-hover:scale-[1.03]" /></div>
        : <div aria-hidden="true" className="display flex aspect-4/3 w-full items-center justify-center bg-sand/60 text-2xl text-stone-400">{room.category}</div>}
      <div className="flex flex-1 flex-col gap-2 p-5">
        <h3 className="display text-xl">{room.name || `${room.category}, room ${room.number}`}</h3>
        <p className="line-clamp-3 text-sm text-stone-600">{room.description}</p>
        <p className="text-xs text-stone-500">
          {[room.shared ? "Shared, booked by the bed" : `Up to ${room.max_adults} adult(s)`, room.bed_configuration || `${room.beds_count} bed(s)`, room.size_sqm && `${Number(room.size_sqm)} m²`].filter(Boolean).join(" · ")}
        </p>
        {!!room.amenities.length && <p className="text-xs text-stone-500">{room.amenities.join(", ")}</p>}
        <div className="mt-auto flex flex-wrap items-end justify-between gap-2 border-t border-sand pt-4">
          <p className="text-sm">From <b className="text-base">{currency} {room.price_per_night}</b> a night{!room.available_to_book && " · currently not for sale"}</p>
          <Link className="link text-sm" to={`${base}/rooms/${room.id}`}>View and book</Link>
        </div>
      </div>
    </article></Tilt>
  );
}

export function Rooms() {
  const { slug, hotel } = useHotel();
  usePageInfo(hotel, "Rooms");
  const { data, error } = useData<Row[]>(`public/hotels/${slug}/rooms/`);
  return (
    <Section title="Rooms and accommodation">
      <ErrorNote message={error} />
      {!data && !error && <Spinner />}
      {data && !data.length && <Nothing what="No rooms are listed yet." />}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {data?.map((r) => <RoomCard key={r.id} room={r} base={`/hotels/${slug}`} currency={hotel.currency} />)}
      </div>
    </Section>
  );
}

/** Which nights are already taken, month by month. */
function Calendar({ from, days, taken }: { from: string; days: number; taken: string[] }) {
  const busy = new Set(taken);
  const start = new Date(`${from}T00:00:00Z`);
  const months = new Map<string, Date[]>();
  for (let i = 0; i < days; i++) {
    const day = new Date(start.getTime() + i * 86400000);
    const month = day.toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
    months.set(month, [...(months.get(month) ?? []), day]);
  }
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {[...months].map(([month, list]) => (
        <div key={month}>
          <p className="mb-1 text-sm font-medium">{month}</p>
          <ol className="grid grid-cols-7 gap-0.5 text-center text-xs">
            {Array.from({ length: (list[0].getUTCDay() + 6) % 7 }, (_, i) => <li key={`pad${i}`} aria-hidden="true" />)}
            {list.map((day) => {
              const iso = day.toISOString().slice(0, 10);
              return (
                <li key={iso} aria-label={`${iso} ${busy.has(iso) ? "taken" : "free"}`}
                  className={`rounded py-1 ${busy.has(iso) ? "bg-slate-200 text-slate-400 line-through" : "bg-emerald-50 text-emerald-900"}`}>
                  {day.getUTCDate()}
                </li>
              );
            })}
          </ol>
        </div>
      ))}
    </div>
  );
}

/** The last step of a booking: choose extras, read the price and the terms, then confirm. */
export function BookingForm({ slug, option, search, onBooked }: { slug: string; option: Row; search: Row; onBooked: (message: string) => void }) {
  const packages = useData<Row[]>(`public/hotels/${slug}/packages/`);
  const [choices, setChoices] = useState<Row>({ children: Number(search.children ?? 0) });
  const [quote, setQuote] = useState<Row | null>(null);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const stay = {
    check_in: search.check_in, check_out: search.check_out, adults: Number(search.adults),
    items: [{ room: option.id, ...(option.bed ? { bed: option.bed } : {}) }],
  };
  const body = (v: Row) => Object.fromEntries(Object.entries({ ...v, ...stay }).filter(([, x]) => x !== "" && x !== null));
  const price = async (v: Row) => {
    const next = await post(`public/hotels/${slug}/quote/`, body(v));
    setChoices(v);
    setAccepted(false);
    setQuote(next);
  };

  if (!quote)
    return (
      <Form submit="See the price" initial={choices} fields={[
        { name: "children", type: "number" },
        ...(packages.data?.length ? [{ name: "package", type: "select" as const, options: packages.data.map((p) => ({ value: p.id, label: p.name })) }] : []),
        { name: "promo_code" },
        { name: "special_requests", type: "textarea" },
      ]} onSubmit={price} />
    );

  const money = (value: string) => `${quote.currency} ${value}`;
  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await post(`public/hotels/${slug}/bookings/`, {
        ...body(choices), accept_terms: true, terms_version: quote.terms.version, expected_total: quote.total,
        payment_option: quote.payment_option,
      });
      const state = r.status === "confirmed" ? "is confirmed" : "is held for you";
      onBooked(`Booking ${r.reference} ${state}. Total ${r.currency} ${r.total}.`);
    } catch (e: any) {
      setError(e.message);
      setBusy(false);
      await price(choices).catch(() => {}); // the price or the terms may have moved: show them as they are now
    }
  };
  const line = (name: string, value: string, strong = false) => (
    <div className={`flex justify-between gap-3 ${strong ? "border-t pt-1 font-semibold" : ""}`}>
      <span>{name}</span><span>{value}</span>
    </div>
  );

  return (
    <div className="space-y-3 text-sm">
      {quote.payment_options?.length > 0 && (
        <fieldset className="space-y-1">
          <legend className="font-medium">How would you like to pay?</legend>
          {quote.payment_options.map((o: Row) => (
            <label key={o.code} className="flex items-center gap-2">
              <input type="radio" name="payment_option" checked={quote.payment_option === o.code}
                onChange={() => (setError(""), price({ ...choices, payment_option: o.code }).catch((e) => setError(e.message)))} />
              {o.label}
            </label>
          ))}
        </fieldset>
      )}
      <div className="space-y-1">
        {quote.rooms.map((room: Row) => (
          <div key={room.title}>
            <p className="font-medium">{room.title}</p>
            {room.nights.map((n: Row) => <div key={n.date} className="pl-3 text-slate-600">{line(`Night of ${n.date}`, money(n.rate))}</div>)}
          </div>
        ))}
        {quote.package && line(`Package: ${quote.package.name}`, money(quote.package.amount))}
        {Number(quote.discount) > 0 && line("Discount", `- ${money(quote.discount)}`)}
        {Number(quote.tax) > 0 && line(`Tax (${Number(quote.tax_rate)}%)`, money(quote.tax))}
        {line(`Total for ${quote.nights} night(s)`, money(quote.total), true)}
        {quote.pay_now && quote.pay_now !== quote.total && line("To pay now", money(quote.pay_now))}
      </div>
      <div className="max-h-48 space-y-2 overflow-y-auto rounded-lg border border-slate-200 p-3" tabIndex={0} aria-label="Booking terms">
        {quote.terms.sections.map((t: Row) => (
          <div key={t.title}>
            <h3 className="font-medium">{t.title}</h3>
            <p className="whitespace-pre-line text-slate-600">{t.text}</p>
          </div>
        ))}
      </div>
      <label className="flex items-start gap-2">
        <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
        <span>I accept these booking terms and the price above.</span>
      </label>
      <ErrorNote message={error} />
      <div className="flex gap-2">
        <Button disabled={!accepted} busy={busy} onClick={confirm}>Confirm booking request</Button>
        <Button variant="secondary" onClick={() => setQuote(null)}>Back</Button>
      </div>
    </div>
  );
}

/** Availability rows as things that can be booked: a whole room, or one bed of a shared room. */
export const bookable = (result: Row): Row[] => [
  ...result.rooms.map((r: Row) => ({ ...r, key: r.id, title: `${r.category} · Room ${r.number}` })),
  ...result.shared_rooms.flatMap((r: Row) => r.free_beds.map((b: Row) => ({ ...r, key: b.id, bed: b.id, stay_price: b.stay_price, title: `${r.category} · Bed ${b.label} in room ${r.number}` }))),
];

export function RoomDetail() {
  const { slug, hotel, guest } = useHotel();
  const { room: id } = useParams();
  const { data: room, error } = useData<Row>(`public/hotels/${slug}/rooms/${id}/`);
  const website = useData<Row>(`public/hotels/${slug}/website/`);
  const [search, setSearch] = useState<Row | null>(null);
  const result = useData<Row>(search ? `public/hotels/${slug}/availability/?${new URLSearchParams(search as Record<string, string>)}` : null);
  const [booking, setBooking] = useState<Row | null>(null);
  const [message, setMessage] = useState("");
  usePageInfo(hotel, room ? room.name || `${room.category} room ${room.number}` : "Room", room?.description, room?.images[0]?.url);

  if (!room) return <div className="p-6">{error ? <ErrorNote message="This room was not found." /> : <Spinner />}</div>;
  const options = result.data ? bookable(result.data).filter((o) => o.id === room.id) : [];
  const facts = [
    ["Type", room.category], ["Sleeps", room.shared ? "Booked by the bed" : `${room.max_adults} adult(s), ${room.max_children} child(ren)`],
    ["Beds", room.bed_configuration || String(room.beds_count)], ["Size", room.size_sqm ? `${Number(room.size_sqm)} m²` : ""],
    ["Floor", room.floor], ["Smoking", room.smoking_allowed ? "Allowed" : "Not allowed"],
    ["Extra bed", room.extra_bed_price ? `${hotel.currency} ${room.extra_bed_price}` : ""], ["Children", room.child_policy],
  ].filter(([, value]) => value);

  return (
    <>
      <Section title={room.name || `${room.category}, room ${room.number}`}>
        {!!room.images.length && (
          <div className="mb-4 grid gap-2 sm:grid-cols-3">
            {room.images.map((i: Row, n: number) => <img key={i.url} src={i.url} loading={n ? "lazy" : "eager"} alt={i.caption || `Photo ${n + 1} of this room`} className={`w-full rounded-xl object-cover ${n ? "aspect-4/3" : "aspect-4/3 sm:col-span-3 sm:aspect-[21/9]"}`} />)}
          </div>
        )}
        <p className="max-w-2xl whitespace-pre-line text-slate-700">{room.description}</p>
        <p className="mt-2">From <b>{hotel.currency} {room.price_per_night}</b> a night, before taxes. Your dates may be priced differently.</p>
        <dl className="mt-3 grid max-w-xl grid-cols-[8rem_1fr] gap-y-1 text-sm">
          {facts.map(([name, value]) => <div key={name} className="contents"><dt className="text-slate-500">{name}</dt><dd>{value}</dd></div>)}
        </dl>
        {!!room.amenities.length && <p className="mt-3 text-sm text-slate-600">Amenities: {room.amenities.join(", ")}</p>}
      </Section>

      <Section title="When it is free">
        <Calendar from={room.calendar_from} days={room.calendar_days} taken={room.unavailable} />
      </Section>

      <Section title="Book this room">
        <div className="card max-w-md">
          <Form submit="Check these dates" onSubmit={async (v) => (setMessage(""), setSearch(v))} fields={[
            { name: "check_in", type: "date", required: true, default: today() },
            { name: "check_out", type: "date", required: true },
            { name: "adults", type: "number", required: true, default: 1 },
          ]} />
        </div>
        <div className="mt-3 space-y-2">
          <ErrorNote message={result.error} />
          {message && <Notice>{message} <Link className="underline" to={`/hotels/${slug}/my-bookings`}>View my bookings</Link></Notice>}
          {result.data && !options.length && <p className="text-sm text-slate-500">This room is not free for those dates and guests.</p>}
          {options.map((o) => (
            <div key={o.key} className="card flex flex-wrap items-center justify-between gap-3">
              <p className="text-sm">{o.title}: {o.nights} night(s), {result.data!.currency} {o.stay_price} before taxes</p>
              {guest ? <Button onClick={() => setBooking(o)}>Book</Button> : <Link className="link text-sm" to={`/login?hotel=${slug}&next=/hotels/${slug}/rooms/${room.id}`}>Sign in to book</Link>}
            </div>
          ))}
        </div>
        {website.data && (
          <p className="mt-3 max-w-2xl text-sm text-slate-500">
            {cancellationText(website.data)} <Link className="underline" to={`/hotels/${slug}/policies/cancellation`}>Cancellation policy</Link>
          </p>
        )}
      </Section>

      {!!website.data?.services.length && (
        <Section title="Additional services">
          <p className="text-sm text-slate-600">{website.data.services.map((s: Row) => s.name).join(" · ")}</p>
        </Section>
      )}

      {!!room.similar.length && (
        <Section title="Similar rooms">
          <div className="grid gap-4 sm:grid-cols-3">
            {room.similar.map((r: Row) => <RoomCard key={r.id} room={r} base={`/hotels/${slug}`} currency={hotel.currency} />)}
          </div>
        </Section>
      )}

      <Modal title={booking ? `Book ${booking.title}` : ""} open={!!booking} onClose={() => setBooking(null)}>
        {booking && <BookingForm slug={slug} option={booking} search={search!} onBooked={(m) => (setBooking(null), setSearch(null), setMessage(m))} />}
      </Modal>
    </>
  );
}
