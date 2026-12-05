/** The platform's own public website. It lists only what the system does. */
import { BedDouble, CalendarCheck, CreditCard, Globe, MessageCircle, ShieldCheck, Users, Utensils, Wrench } from "lucide-react";
import { useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { BrandLogo } from "../components/Brand";
import type { Row } from "../lib/api";
import { useData } from "../components/ui";
import { setPage } from "../lib/seo";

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

const LINKS = ["features", "benefits", "services", "pricing", "contact"];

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

  useEffect(() => {
    setPage({
      title: `${name}: hotel and hostel management software`,
      description: "Reservations, front desk, payments, restaurant, housekeeping, staff and a booking website for each hotel and hostel.",
      image: "/og-image.png",
      jsonLd: { "@type": "SoftwareApplication", name, applicationCategory: "BusinessApplication", operatingSystem: "Web" },
    });
  }, [name]);

  const list = (items: string[][]) => (
    <div className="grid gap-3 md:grid-cols-3">
      {items.map(([title, text]) => (
        <div key={title} className="card">
          <h3 className="font-medium">{title}</h3>
          <p className="text-sm text-slate-600">{text}</p>
        </div>
      ))}
    </div>
  );
  const section = (id: string, title: string, children: React.ReactNode) => (
    <section id={id} className="mx-auto max-w-5xl scroll-mt-16 px-4 py-10">
      <h2 className="mb-4 text-2xl font-semibold">{title}</h2>
      {children}
    </section>
  );

  return (
    <>
      <header className="sticky top-0 z-30 flex items-center gap-4 border-b border-slate-200 bg-white px-4 py-3">
        <a href="#top" className="flex items-center gap-2 font-semibold"><BrandLogo />{name}</a>
        <HiddenDoor />
        <nav aria-label="Main" className="flex gap-3 text-sm">
          {LINKS.map((l) => <a key={l} href={`#${l}`} className="capitalize text-slate-600 hover:text-slate-900 max-sm:hidden">{l}</a>)}
          <a href="#contact" className="text-brand underline sm:hidden">Contact</a>
        </nav>
      </header>
      <main id="top">
        <div className="bg-slate-900 text-white">
          <div className="mx-auto max-w-5xl px-4 py-20">
            <img src="/logo.png" alt={`${name} logo`} width={512} height={512} className="mb-6 size-28 rounded-2xl bg-white p-2" />
            <h1 className="max-w-2xl text-3xl font-bold md:text-5xl">Run your hotel or hostel from one system</h1>
            <p className="mt-3 max-w-xl text-slate-300">Bookings, front desk, payments, housekeeping, staff and a website where guests book directly.</p>
            <a href="#contact" className="mt-6 inline-block rounded-lg bg-brand px-4 py-2 font-medium">Talk to us</a>
          </div>
        </div>
        {section("features", "Features", (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {FEATURES.map(({ icon: Icon, title, text }) => (
              <div key={title} className="card">
                <Icon className="mb-2 size-6 text-brand" aria-hidden="true" />
                <h3 className="font-medium">{title}</h3>
                <p className="text-sm text-slate-600">{text}</p>
              </div>
            ))}
          </div>
        ))}
        {section("benefits", "Why use it", list(BENEFITS))}
        {section("services", "Services", list(SERVICES))}
        {section("pricing", "Pricing", <p className="card whitespace-pre-line text-slate-700">{data?.pricing || "Ask us for a quotation for your property."}</p>)}
        {section("contact", "Contact", (
          <div className="card space-y-1 text-sm">
            {data?.contact_email && <p>Email: <a className="text-brand underline" href={`mailto:${data.contact_email}`}>{data.contact_email}</a></p>}
            {data?.contact_phone && <p>Phone: <a className="text-brand underline" href={`tel:${data.contact_phone}`}>{data.contact_phone}</a></p>}
            {data?.whatsapp && <p>WhatsApp: {data.whatsapp}</p>}
            {data && !data.contact_email && !data.contact_phone && !data.whatsapp && <p className="text-slate-600">Contact details have not been published yet.</p>}
          </div>
        ))}
      </main>
      <footer className="border-t border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
        {name} · <a className="underline" href="/privacy">Privacy policy</a> · <a className="underline" href="/terms">Terms of service</a>
      </footer>
      <WhatsAppButton number={data?.whatsapp} />
    </>
  );
}
