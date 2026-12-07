/** How each module presents itself. What a module can do stays in modules.tsx; this is only how it looks. */
import { BedDouble, Users } from "lucide-react";
import type { ReactNode } from "react";
import type { Row } from "./lib/api";
import { label } from "./components/ui";

export type CardView = {
  title: (r: Row) => ReactNode;
  subtitle?: (r: Row) => ReactNode;
  /** shown as a badge */
  status?: (r: Row) => string | undefined;
  body?: (r: Row) => ReactNode;
  image?: (r: Row) => string | undefined;
};

export type View = {
  description: string;
  /** a grid of cards, or columns by status; a plain table can always be chosen instead */
  cards?: CardView;
  board?: { columns: string[]; by?: string };
};

const text = (value: unknown) => (value ? String(value) : "");

export const VIEWS: Record<string, View> = {
  guests: { description: "The people who stay with you, with their contact details and VIP marks." },
  rooms: {
    description: "Every room and its state right now.",
    cards: {
      title: (r) => <>Room <span>{r.number}</span></>,
      subtitle: (r) => [r.name, r.floor && `Floor ${r.floor}`].filter(Boolean).join(" · "),
      status: (r) => r.status,
      image: (r) => r.images?.[0]?.image,
      body: (r) => (
        <div className="flex items-center justify-between text-sm text-slate-600">
          <span className="flex items-center gap-1.5">{r.max_adults ? <><Users className="size-4 text-slate-400" aria-hidden="true" />{r.max_adults}</> : <BedDouble className="size-4 text-slate-400" aria-hidden="true" />}</span>
          {r.effective_price && <span><b className="text-ink">{r.effective_price}</b> a night</span>}
        </div>
      ),
    },
  },
  "room-categories": { description: "Kinds of room, their base price and how many they sleep." },
  beds: { description: "Beds sold one by one in shared rooms." },
  amenities: { description: "What rooms offer, shown to guests." },
  "room-blocks": { description: "Dates when a room is held back from sale." },
  housekeeping: { description: "Cleaning work from assignment to inspection.", board: { columns: ["pending", "assigned", "in_progress", "cleaned", "inspected", "done"] },
    cards: { title: (r) => `Room ${r.room_number}`, subtitle: (r) => text(r.instructions), status: (r) => r.priority, body: (r) => r.scheduled_for && <p className="text-xs text-slate-500">For {r.scheduled_for}</p> } },
  maintenance: { description: "Faults from report to repair, with their cost.", board: { columns: ["reported", "assigned", "in_progress", "completed", "cancelled"] },
    cards: { title: (r) => (r.room_number ? `Room ${r.room_number}` : r.location || label(r.category)), subtitle: (r) => text(r.description), status: (r) => r.priority, body: (r) => <p className="text-xs text-slate-500">{label(r.category ?? "")}{Number(r.cost) > 0 && ` · cost ${r.cost}`}</p> } },
  "service-requests": { description: "What guests have asked for, from the desk or their room code.", board: { columns: ["new", "pending", "accepted", "in_progress", "completed", "cancelled"] },
    cards: { title: (r) => label(r.kind ?? "Request"), subtitle: (r) => text(r.notes), body: (r) => <p className="text-xs text-slate-500">{[r.room_number && `Room ${r.room_number}`, r.source && label(r.source), Number(r.total) > 0 && `total ${r.total}`].filter(Boolean).join(" · ")}</p> } },
  services: { description: "Extras you sell: laundry, transport, room service and more.",
    cards: { title: (r) => r.name, subtitle: (r) => label(r.category ?? ""), status: (r) => (r.is_active ? "active" : "deactivated"), body: (r) => <p className="text-lg font-semibold">{r.price}</p> } },
  "qr-codes": { description: "Codes guests scan to ask for service from a room or table." },
  complaints: { description: "Problems guests reported and how they were answered." },
  "contact-messages": { description: "Messages visitors sent from your website's contact page. Reply by email." },
  feedback: { description: "Ratings and comments visitors left on your website." },
  "platform-contact": { description: "Messages sent from the NTS Hospitality Hub website's contact form." },
  "platform-feedback": { description: "Feedback from the NTS Hospitality Hub website and from every hotel's website." },
  "lost-items": { description: "Things left behind and where they went." },
  reviews: { description: "Guest reviews waiting for approval, and your replies." },
  menu: { description: "What the restaurant serves.",
    cards: { title: (r) => r.name, subtitle: (r) => text(r.category), status: (r) => (r.is_available ? "available" : "out_of_service"), body: (r) => <p className="text-lg font-semibold">{r.price}</p> } },
  orders: { description: "Restaurant orders from kitchen to payment.", board: { columns: ["placed", "preparing", "ready", "served", "cancelled"] },
    cards: { title: (r) => (r.table ? `Table ${r.table}` : "Order"), subtitle: (r) => (r.items ?? []).map((i: Row) => `${i.quantity}× ${i.name ?? i.item_name ?? ""}`).join(", "), body: (r) => <p className="text-sm"><b>{r.total}</b>{r.settlement && <span className="text-slate-500"> · {label(r.settlement)}</span>}</p> } },
  "sale-payments": { description: "Every restaurant and service payment. Mistakes are reversed, never deleted." },
  payments: { description: "Money received for bookings, with anything needing a second look." },
  invoices: { description: "Invoices, credit notes and debit notes." },
  "refund-payouts": { description: "Refunds sent to guests by mobile money. Each needs approval." },
  "fixed-assets": { description: "Buildings, equipment and vehicles, with their book value." },
  expenses: { description: "Running costs. A wrong entry is voided, not removed." },
  "rate-rules": { description: "Season, weekend, long-stay and occupancy pricing." },
  "corporate-accounts": { description: "Companies with agreed discounts." },
  packages: { description: "Stays bundled with services.",
    cards: { title: (r) => r.name, subtitle: (r) => `Minimum ${r.min_nights} night(s)`, status: (r) => (r.is_active ? "active" : "deactivated"), body: (r) => <p><span className="text-lg font-semibold">{r.price}</span>{Number(r.room_discount_percent) > 0 && <span className="text-sm text-slate-500"> · {r.room_discount_percent}% off rooms</span>}</p> } },
  promotions: { description: "Discount codes and how often they were used." },
  venues: { description: "Halls and spaces for events.",
    cards: { title: (r) => r.name, subtitle: (r) => `Up to ${r.capacity} people`, status: (r) => (r.is_active ? "active" : "deactivated"), body: (r) => <p><span className="text-lg font-semibold">{r.price_per_day}</span><span className="text-sm text-slate-500"> a day</span></p> } },
  "event-inquiries": { description: "Requests from the website, waiting for a quotation." },
  events: { description: "Booked events and what is still to be paid." },
  inventory: { description: "Stock on hand, with items running low." },
  suppliers: { description: "Who you buy from and what you owe them." },
  purchases: { description: "Purchase requests, approvals and supplier payments." },
  staff: { description: "Who can sign in, and with what role." },
  employees: { description: "Employment records." },
  departments: { description: "How your team is organised." },
  roles: { description: "What each role is allowed to do." },
  rota: { description: "Who works when." },
  holidays: { description: "Public holidays, not counted as leave." },
  "performance-reviews": { description: "Periodic reviews and employees' acknowledgements." },
  attendance: { description: "Clock-in and clock-out times." },
  salaries: { description: "Basic pay and components, with the date each took effect." },
  payslips: { description: "Monthly payslips and their payment." },
  leave: { description: "Leave waiting for a decision, and past requests." },
  payroll: { description: "Monthly payroll from draft to approval." },
  branches: { description: "Your properties and their contact details." },
  hotels: { description: "Hotels on the platform and their standing." },
  backups: { description: "Encrypted backups and their verification." },
  "website-photos": { description: "Pictures shown in your website's gallery.",
    cards: { title: (r) => r.caption || "Photo", subtitle: (r) => `Order ${r.sort_order}`, image: (r) => r.image } },
};
