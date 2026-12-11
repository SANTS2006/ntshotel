/** What the sidebar, breadcrumbs and "go to" search list. Visibility is a convenience: the server decides access. */
import {
  Activity, Armchair, Banknote, BedDouble, BedSingle, BookOpen, Briefcase, Brush, Building, Building2, CalendarCheck, CalendarDays,
  CalendarOff, CalendarRange, ClipboardList, Clock, ConciergeBell, CreditCard, DatabaseBackup, FileBarChart, FileText,
  Globe, HandCoins, Heart, KeyRound, Landmark, LayoutDashboard, LifeBuoy, Mail, MessageSquare, Package, PartyPopper, Percent,
  QrCode, Receipt, ScrollText, Search, Settings, ShieldCheck, ShoppingCart, Sparkles, Star, Tag, Ticket, Truck, UserCog,
  UserRound, Users, UtensilsCrossed, Wallet, Wrench, type LucideIcon,
} from "lucide-react";
import { isCustomer, type Me } from "../lib/auth";
import { RESOURCES } from "../modules";

export type NavItem = { to: string; label: string; icon: LucideIcon; group: string };

const ICONS: Record<string, LucideIcon> = {
  guests: UserRound, rooms: BedDouble, "room-categories": Tag, beds: BedSingle, amenities: Sparkles, "room-blocks": CalendarOff,
  housekeeping: Brush, maintenance: Wrench, "service-requests": ConciergeBell, services: Armchair, "qr-codes": QrCode,
  complaints: MessageSquare, "lost-items": Search, reviews: Star, menu: BookOpen, orders: UtensilsCrossed,
  "sale-payments": Receipt, payments: CreditCard, invoices: FileText, "refund-payouts": HandCoins, "fixed-assets": Landmark,
  expenses: Wallet, "rate-rules": CalendarRange, "corporate-accounts": Briefcase, packages: Package, promotions: Percent,
  venues: Building, "event-inquiries": LifeBuoy, events: PartyPopper, inventory: ClipboardList, suppliers: Truck,
  purchases: ShoppingCart, staff: UserCog, employees: Users, departments: Building2, roles: KeyRound, rota: CalendarDays,
  holidays: Heart, "performance-reviews": Star, attendance: Clock, salaries: Banknote, payslips: Ticket, leave: CalendarOff,
  payroll: Banknote, "contact-messages": Mail, "platform-contact": Mail, feedback: Star, "platform-feedback": Star, branches: Building2, hotels: Building2, backups: DatabaseBackup,
};

const GROUPS = ["Overview", "Front desk", "Guests", "Rooms", "Operations", "Restaurant", "Events", "Pricing", "Money", "Stock",
  "People", "Hotel", "Platform"];

/** A guest's own area, for the hotel where their account was made. */
const guestPages = (hotel: string): NavItem[] => [
  { group: "Overview", to: "/app", label: "Dashboard", icon: LayoutDashboard },
  { group: "My stays", to: "/app/my-bookings", label: "My bookings", icon: CalendarCheck },
  { group: "My stays", to: "/app/my-receipts", label: "Receipts", icon: Receipt },
  { group: "My stays", to: "/app/my-requests", label: "Problems and requests", icon: MessageSquare },
  { group: "Hotel", to: `/hotels/${hotel}`, label: "Book a room", icon: BedDouble },
  { group: "Account", to: "/account", label: "Profile and settings", icon: UserRound },
];

const grouped = (names: string[], all: NavItem[]) =>
  names.map((group) => ({ group, items: all.filter((i) => i.group === group) })).filter((g) => g.items.length);

/** Every screen there is for anyone, to tell "not for your role" apart from "no such page". */
export function everyScreen(): string[] {
  const all = () => true;
  const staff = [{ is_platform_admin: false }, { is_platform_admin: true }]
    .flatMap((who) => navigation(who as Me, all)).flatMap((g) => g.items.map((i) => i.to));
  return [...staff, ...guestPages("").map((i) => i.to).filter((to) => to.startsWith("/app/"))];
}

export function navigation(me: Me | null, can: (...codes: string[]) => boolean): { group: string; items: NavItem[] }[] {
  if (isCustomer(me)) return grouped(["Overview", "My stays", "Hotel", "Account"], guestPages(me!.tenant ?? ""));
  const platform = !!me?.is_platform_admin;
  if (me?.billing_locked && !platform) return grouped(["Hotel"], [{ group: "Hotel", to: "/app/billing", label: "Plan and billing", icon: CreditCard }]);
  const hotel = !platform;
  const wide = hotel && !me?.branch;
  const pages: (NavItem & { show: boolean })[] = [
    { group: "Overview", to: "/app", label: "Dashboard", icon: LayoutDashboard, show: true },
    { group: "Overview", to: "/app/reports", label: "Reports", icon: FileBarChart, show: hotel && can("reports.view_all", "reports.view_branch", "accounting.view", "inventory.manage", "staff.manage", "housekeeping.manage", "maintenance.manage", "payroll.view_all") },
    { group: "Overview", to: "/app/my-work", label: "My work", icon: Clock, show: hotel },
    { group: "Front desk", to: "/app/reservations", label: "Reservations", icon: CalendarCheck, show: hotel && can("reservations.view") },
    { group: "Front desk", to: "/app/groups", label: "Group bookings", icon: Users, show: hotel && can("reservations.view") },
    { group: "Money", to: "/app/shifts", label: "Cashier shift", icon: Wallet, show: hotel && can("shifts.manage", "payments.view_all") },
    { group: "Money", to: "/app/withdrawals", label: "Withdrawals", icon: Banknote, show: wide && can("payments.withdraw") },
    { group: "Hotel", to: "/app/website", label: "Website", icon: Globe, show: wide && can("website.manage", "settings.manage") },
    { group: "Hotel", to: "/app/privacy", label: "Guest privacy", icon: ShieldCheck, show: wide && can("settings.manage") },
    { group: "Hotel", to: "/app/billing", label: "Plan and billing", icon: CreditCard, show: wide && can("settings.manage") },
    { group: "Hotel", to: "/app/settings", label: "Settings", icon: Settings, show: wide && can("settings.manage") },
    { group: "Platform", to: "/app/analytics", label: "Analytics", icon: FileBarChart, show: platform },
    { group: "Platform", to: "/app/plan-migration", label: "Move hotels between plans", icon: Tag, show: platform },
    { group: "Platform", to: "/app/platform-withdrawals", label: "Revenue withdrawals", icon: Banknote, show: platform },
    { group: "Platform", to: "/app/global-data", label: "Global data", icon: DatabaseBackup, show: platform },
    { group: "Platform", to: "/app/health", label: "System health", icon: Activity, show: platform },
    { group: "Platform", to: "/app/platform-pages", label: "Privacy and terms", icon: ShieldCheck, show: platform },
    { group: platform ? "Platform" : "Hotel", to: "/app/audit", label: "Audit log", icon: ScrollText, show: platform || can("audit.view") },
  ];
  const modules = RESOURCES
    .filter((r) => (r.perms.includes("platform") ? platform : hotel && can(...r.perms)))
    .map((r) => ({ group: r.group, to: `/app/${r.slug}`, label: r.title, icon: ICONS[r.slug] ?? FileText }));
  const all: NavItem[] = [...pages.filter((p) => p.show), ...modules];
  // the platform administrator manages hotels first: their group leads and Hotels is its first item
  if (platform) all.sort((a, b) => Number(b.to === "/app/hotels") - Number(a.to === "/app/hotels"));
  const names = [...new Set([...(platform ? ["Platform"] : []), ...GROUPS, ...all.map((i) => i.group)])];
  return grouped(names, all);
}
