/** The platform's own public website. It lists only what the system does. */
import { ArrowRight, BedDouble, CalendarCheck, CreditCard, Globe, Mail, MessageCircle, Phone, ShieldCheck, Users, Utensils, Wrench } from "lucide-react";
import { lazy, Suspense, useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { BrandLogo } from "../components/Brand";
import { ContactForm, FeedbackButton, WhatsAppLink } from "../components/SiteForms";
import { Parallax, Reveal, ScrollProgress, Tilt } from "../components/Motion";
import { InstallApp } from "../components/InstallApp";
import { useAuth } from "../lib/auth";
import { ThemeToggle } from "../components/ThemeToggle";
import type { Row } from "../lib/api";
import { useData } from "../components/ui";
import { setPage } from "../lib/seo";

const Hero3D = lazy(() => import("../components/Hero3D"));
const canDraw3D = () => typeof window !== "undefined" && "WebGLRenderingContext" in window;

const FAQ = [
  ["Who is it for?", "Hotels, guest houses and hostels that want bookings, the front desk, payments, housekeeping and staff in one place."],
  ["Does each property get its own website?", "Yes. Every property has its own booking website with rooms, photos, policies, a contact form and direct booking."],
  ["Is one hotel's data visible to another?", "No. Each property's data is kept apart, and staff only ever see their own property."],
  ["How do guests pay?", "Through the payment methods the payment provider offers. A booking is only confirmed after the provider confirms the payment to our servers."],
  ["How do I get started?", "Send us a message from the contact section and we will set up your property."],
] as const;

const FEATURES = [
  { icon: CalendarCheck, title: "Reservations and front desk", text: "Availability that cannot double-book, check-in, check-out and guest folios." },
  { icon: BedDouble, title: "Rooms and dorm beds", text: "Sell private rooms or single beds, with seasonal and weekend rates, promotions and packages." },
  { icon: CreditCard, title: "Payments and invoices", text: "Cash desk with shifts, online payments, receipts, numbered invoices, refunds and credit notes." },
  { icon: Globe, title: "A website for every hotel", text: "Rooms, photos, offers, reviews and online booking under your own colours." },
  { icon: Utensils, title: "Restaurant, services and events", text: "Orders charged to the room, guest requests by QR code, venues and event bookings." },
  { icon: Wrench, title: "Housekeeping and maintenance", text: "Cleaning tasks, inspections, repair tickets and rooms taken out of sale." },
  { icon: Users, title: "Staff, leave and payroll", text: "Roles and permissions, rotas, attendance, leave, performance reviews and payslips." },
  { icon: ShieldCheck, title: "Separation and security", text: "Each hotel sees only its own data. Two-step sign-in, audit log and encrypted backups." },
];

const BENEFITS = [
  ["One place for the whole property", "Front desk, kitchen, housekeeping and accounts work from the same records."],
  ["Several branches, one account", "Branch staff see their branch; owners see everything."],
  ["Money that can be checked", "Payments are never deleted to correct a mistake; corrections are recorded beside them."],
];

const SERVICES = [
  ["Hotel onboarding", "We set up your hotel and your first administrator account."],
  ["Hosted software", "Nothing to install: staff and guests use a web browser."],
  ["Backups", "Nightly encrypted backups of your records."],
];

const LINKS = ["features", "benefits", "services", "faq", "pricing", "contact"];

/** Five clicks on the empty part of the bar open the sign-in page. A convenience only: sign-in is what protects it. */
function HiddenDoor() {
  const navigate = useNavigate();
  const clicks = useRef<number[]>([]);
  return (
    <div data-testid="hidden-door" aria-hidden="true" className="h-8 flex-1" onClick={() => {
      const now = Date.now();
      clicks.current = [...clicks.current.filter((t) => now - t < 3000), now];
      if (clicks.current.length >= 5) navigate("/login");
    }} />
  );
}

export function WhatsAppButton({ number }: { number?: string }) {
  const digits = (number ?? "").replace(/\D/g, "");
  if (!digits) return null;
  return (
    <a href={`https://wa.me/${digits}`} target="_blank" rel="noreferrer" aria-label="Chat on WhatsApp"
      className="fixed bottom-4 right-4 z-40 rounded-full bg-emerald-600 p-3 text-white shadow-lg hover:bg-emerald-700">
      <MessageCircle className="size-6" />
    </a>
  );
}

export function Platform() {
  const { data } = useData<Row>("public/platform/");
  const name = data?.name ?? "NTSHOTEL";
  const { me } = useAuth();

  useEffect(() => {
    setPage({
      title: `${name}: hotel and hostel management software`,
      description: "Reservations, front desk, payments, restaurant, housekeeping, staff and a booking website for each hotel and hostel.",
      image: "/og-image.png",
      jsonLd: { "@graph": [
        { "@type": "Organization", name, url: window.location.origin, logo: `${window.location.origin}/icon-512.png`,
          email: data?.contact_email || undefined, telephone: data?.contact_phone || undefined },
        { "@type": "WebSite", name, url: window.location.origin },
        { "@type": "SoftwareApplication", name, applicationCategory: "BusinessApplication", operatingSystem: "Web",
          offers: { "@type": "Offer", availability: "https://schema.org/InStock" } },
        { "@type": "FAQPage", mainEntity: FAQ.map(([q, a]) => ({ "@type": "Question", name: q, acceptedAnswer: { "@type": "Answer", text: a } })) },
      ] },
    });
  }, [name, data?.contact_email, data?.contact_phone]);

  const list = (items: string[][]) => (
    <div className="grid gap-6 md:grid-cols-3">
      {items.map(([title, text]) => (
        <Tilt key={title}>
          <div className="card h-full !p-6">
            <span aria-hidden="true" className="mb-4 block h-1 w-10 rounded-full bg-gold" />
            <h3 className="font-semibold">{title}</h3>
            <p className="mt-2 text-sm leading-relaxed text-slate-600">{text}</p>
          </div>
        </Tilt>
      ))}
    </div>
  );
  const section = (id: string, eyebrow: string, title: string, children: React.ReactNode, tone = "") => (
    <section id={id} className={`scroll-mt-16 ${tone}`}>
      <div className="mx-auto max-w-6xl px-5 py-16 lg:py-24">
        <Reveal>
          <p className="eyebrow !text-brand">{eyebrow}</p>
          <h2 className="display mb-10 mt-2 text-3xl md:text-4xl">{title}</h2>
        </Reveal>
        {children}
      </div>
    </section>
  );

  return (
    <div className="bg-surface">
      <ScrollProgress />
      <header className="sticky top-0 z-30 border-b border-line bg-surface/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-5">
          <a href="#top" className="flex items-center gap-2.5 text-sm font-semibold tracking-[0.16em]"><BrandLogo />{name}</a>
          <HiddenDoor />
          <nav aria-label="Main" className="flex items-center gap-6 text-sm">
            {LINKS.map((l) => <a key={l} href={`#${l}`} className="capitalize text-slate-600 transition hover:text-ink max-sm:hidden">{l}</a>)}
            <a href="#contact" className="link sm:hidden">Contact</a>
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <InstallApp />
            {me && <a href="/app" className="inline-flex min-h-10 items-center rounded-lg bg-brand px-3 text-sm font-medium text-white hover:brightness-110">Open system</a>}
            <ThemeToggle />
          </div>
        </div>
      </header>
      <main id="top">
        <div className="relative overflow-hidden bg-navy text-white">
          <div aria-hidden="true" className="pointer-events-none absolute -right-32 -top-32 size-[36rem] rounded-full border border-gold/20" />
          <div className="mx-auto grid max-w-6xl items-center gap-12 px-5 py-20 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)] lg:py-28">
            <div className="relative">
              <p className="eyebrow !text-gold">Hotel and hostel management</p>
              <h1 className="display mt-4 text-4xl leading-[1.08] md:text-6xl">Run your hotel or hostel from one system</h1>
              <p className="mt-6 max-w-xl text-base leading-relaxed text-slate-300">Bookings, front desk, payments, housekeeping, staff and a website where guests book directly.</p>
              <div className="mt-8 flex flex-wrap gap-3">
                <a href="#contact" className="inline-flex min-h-12 items-center gap-2 rounded-lg bg-brand px-6 text-sm font-medium transition hover:brightness-110">Talk to us<ArrowRight className="size-4" aria-hidden="true" /></a>
                <a href="#features" className="inline-flex min-h-12 items-center rounded-lg border border-white/25 px-6 text-sm font-medium transition hover:bg-white/10">See what it does</a>
              </div>
            </div>
            <Parallax className="relative mx-auto aspect-square w-full max-w-md max-lg:hidden" amount={30}>
              <div aria-hidden="true" className="absolute inset-6 rounded-full bg-brand/25 blur-3xl" />
              {canDraw3D()
                ? <Suspense fallback={null}><Hero3D color="#26446e" /></Suspense>
                : <img src="/logo.png" alt={`${name} logo`} width={512} height={512} className="relative w-full rounded-[2rem] logo-chip p-8" />}
            </Parallax>
          </div>
        </div>
        {section("features", "Features", "Everything the property needs", (
          <ul className="grid gap-6 sm:grid-cols-2">
            {FEATURES.map(({ icon: Icon, title, text }) => (
              <li key={title}><Tilt><div className="card flex h-full gap-5 !p-6">
                <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-brand/10 text-brand"><Icon className="size-5" aria-hidden="true" /></span>
                <span>
                  <h3 className="font-semibold">{title}</h3>
                  <p className="mt-1 text-sm leading-relaxed text-slate-600">{text}</p>
                </span>
              </div></Tilt></li>
            ))}
          </ul>
        ))}
        {section("benefits", "Benefits", "Why use it", list(BENEFITS), "bg-ivory")}
        {section("services", "Services", "What we do for you", list(SERVICES))}
        {section("faq", "Questions", "Good to know", (
          <div className="grid gap-4 md:grid-cols-2">
            {FAQ.map(([q, a], i) => (
              <Reveal key={q} delay={(i % 2) * 0.08}>
                <details className="card group !p-5">
                  <summary className="cursor-pointer list-none font-semibold marker:hidden">{q}</summary>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">{a}</p>
                </details>
              </Reveal>
            ))}
          </div>
        ), "bg-ivory")}
        {section("pricing", "Pricing", "A price for your property", (
          <Reveal><p className="max-w-2xl whitespace-pre-line rounded-2xl border border-gold/40 bg-ivory p-8 text-lg leading-relaxed text-slate-700 shadow-float">{data?.pricing || "Ask us for a quotation for your property."}</p></Reveal>
        ))}
        {section("contact", "Contact", "Talk to us", (
          <div className="grid items-start gap-8 lg:grid-cols-2">
          <div className="space-y-3 text-base">
            {data?.contact_email && <p className="flex items-center gap-3"><Mail className="size-5 text-gold" aria-hidden="true" />Email: <a className="link" href={`mailto:${data.contact_email}`}>{data.contact_email}</a></p>}
            {data?.contact_phone && <p className="flex items-center gap-3"><Phone className="size-5 text-gold" aria-hidden="true" />Phone: <a className="link" href={`tel:${data.contact_phone}`}>{data.contact_phone}</a></p>}
            {data?.whatsapp && <p className="flex items-center gap-3"><MessageCircle className="size-5 text-gold" aria-hidden="true" />WhatsApp: {data.whatsapp}</p>}
            {data && !data.contact_email && !data.contact_phone && !data.whatsapp && <p className="text-slate-600">Contact details have not been published yet.</p>}
            <WhatsAppLink number={data?.whatsapp} text={`Hello ${name}`} />
          </div>
          <div className="card">
            <h3 className="mb-3 text-lg font-bold">Send us a message</h3>
            <ContactForm base="public/platform" who={name} privacy="/privacy" />
          </div>
          </div>
        ), "bg-canvas")}
      </main>
      <footer className="bg-navy px-5 py-10 text-center text-sm text-slate-400">
        {name} · <a className="underline hover:text-white" href="/privacy">Privacy policy</a> · <a className="underline hover:text-white" href="/terms">Terms of service</a> · <FeedbackButton base="public/platform" who={name} />
      </footer>
      <WhatsAppButton number={data?.whatsapp} />
    </div>
  );
}
