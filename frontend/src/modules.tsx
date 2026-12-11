/** Screens that are a list, a create form and row actions. Field names match the API (see /api/docs/). */
import { Link } from "react-router-dom";
import type { Resource } from "./components/ResourcePage";
import { label, type Field } from "./components/ui";
import type { Row } from "./lib/api";

const f = (name: string, extra: Partial<Field> = {}): Field => ({ name, ...extra });
const req = (name: string, extra: Partial<Field> = {}): Field => ({ name, required: true, ...extra });
const select = (name: string, options: string, extra: Partial<Field> = {}): Field => ({ name, type: "select", options: options.split(" "), ...extra });
const ref = (name: string, endpoint: string, caption?: (r: Row) => string, extra: Partial<Field> = {}): Field => ({ name, type: "ref", endpoint, caption, ...extra });
const cols = (keys: string) => keys.split(" ").map((key) => ({ key }));

const METHOD = "cash bank_transfer mobile_money card";
const PRIORITY = "low normal high critical";
const room = (name = "room", extra: Partial<Field> = {}) => ref(name, "rooms/", (r) => `Room ${r.number}`, extra);
const category = (name = "category", extra: Partial<Field> = {}) => ref(name, "room-categories/", undefined, extra);
const branch = ref("branch", "branches/", undefined, { help: "Needed for hotel-level accounts." });
const staffRef = (name: string, extra: Partial<Field> = {}) => ref(name, "staff/", (r) => r.full_name || r.email, extra);
const resource = (r: Resource) => r;
const PLAN_FIELDS: Field[] = [req("name"), req("code", { help: "A short name for the plan, like starter. It cannot be changed later." }), f("description"),
  req("price", { type: "money" }), f("annual_price", { type: "money", label: "Annual price", help: "Optional, for a monthly plan: what a hotel pays to settle 12 months at once. Hotels choose this on their billing page." }),
  select("currency", "SLE USD EUR GBP NGN GHS GMD LRD GNF XOF KES UGX TZS ZAR", { default: "SLE" }), select("interval", "monthly quarterly yearly", { default: "monthly" }),
  f("trial_days", { type: "number", help: "Free days before the first invoice." }),
  f("max_rooms", { type: "number", help: "Leave empty for no limit." }), f("max_branches", { type: "number", help: "Leave empty for no limit." }), f("max_staff", { type: "number", label: "Most staff accounts", help: "Leave empty for no limit." }), f("max_storage_mb", { type: "number", label: "Picture storage (MB)", help: "Website and room pictures. Leave empty for no limit." }),
  { name: "features", type: "checks", options: ["restaurant", "events", "inventory", "payroll", "hr", "marketing"], default: [], label: "Included features" },
  f("is_active", { type: "checkbox", label: "Offered to hotels", default: true })];

export const RESOURCES: Resource[] = [
  resource({
    slug: "guests", title: "Guests", group: "Front desk", endpoint: "guests/", perms: ["reservations.view"],
    columns: cols("full_name email phone nationality is_vip"),
    create: { perms: ["reservations.manage"], fields: [req("full_name"), f("email", { type: "email" }), f("phone"), f("nationality"), f("id_type"), f("id_number"), f("notes", { type: "textarea" }), branch] },
    edit: { perms: ["reservations.manage"], fields: [req("full_name"), f("email", { type: "email" }), f("phone"), f("notes", { type: "textarea" }), f("is_vip", { type: "checkbox", label: "VIP" })] },
  }),
  resource({
    slug: "rooms", title: "Rooms", group: "Rooms", endpoint: "rooms/", perms: ["rooms.view"],
    columns: [...cols("number name floor status effective_price max_adults"), { key: "images", title: "Photos", render: (r) => (
      <span className="flex gap-1">{(r.images ?? []).slice(0, 3).map((i: Row) => <a key={i.id} href={i.image} target="_blank" rel="noreferrer"><img src={i.image} alt={i.caption || `Room ${r.number}`} className="size-8 rounded object-cover" /></a>)}</span>
    ) }],
    create: { perms: ["rooms.manage"], fields: [req("number"), category("category", { required: true }), f("name"), f("floor"), f("price_per_night", { type: "money", help: "Empty uses the category price." }), f("max_adults", { type: "number" }), branch] },
    edit: { perms: ["rooms.manage"], fields: [
      f("name"), f("description", { type: "textarea", help: "Shown on the hotel's website." }), f("price_per_night", { type: "money" }),
      f("max_adults", { type: "number" }), f("max_children", { type: "number" }), f("beds_count", { type: "number", label: "Number of beds" }),
      f("bed_configuration"), f("size_sqm", { type: "money", label: "Size (m²)" }), f("floor"), f("child_policy"),
      f("amenities", { type: "multiref", endpoint: "amenities/" }), f("smoking_allowed", { type: "checkbox" }),
      f("is_active", { type: "checkbox", label: "Active" }),
    ] },
    actions: [
      { label: "Set status", path: "set-status/", perms: ["rooms.set_status", "rooms.manage"], fields: [select("status", "available occupied reserved dirty cleaning out_of_service maintenance", { required: true })] },
      { label: "Add photo", path: "images/", perms: ["rooms.manage"], fields: [req("image", { type: "file" }), f("caption")] },
    ],
  }),
  resource({
    slug: "room-categories", title: "Room categories", group: "Rooms", endpoint: "room-categories/", perms: ["rooms.view"],
    columns: cols("name base_price max_occupancy is_shared is_active"),
    create: { perms: ["rooms.manage"], fields: [req("name"), req("base_price", { type: "money" }), f("max_occupancy", { type: "number" }), f("is_shared", { type: "checkbox", label: "Shared (sold per bed)" })] },
    edit: { perms: ["rooms.manage"], fields: [req("name"), req("base_price", { type: "money" }), f("is_active", { type: "checkbox", label: "Active" })] },
  }),
  resource({
    slug: "beds", title: "Beds", group: "Rooms", endpoint: "beds/", perms: ["rooms.view"],
    columns: cols("label bed_type price_per_night is_active"),
    create: { perms: ["rooms.manage"], fields: [room("room", { required: true }), req("label"), select("bed_type", "single double bunk_top bunk_bottom"), f("price_per_night", { type: "money" })] },
  }),
  resource({
    slug: "amenities", title: "Amenities", group: "Rooms", endpoint: "amenities/", perms: ["rooms.view"],
    columns: cols("name icon"),
    create: { perms: ["rooms.manage"], fields: [req("name"), f("icon")] },
    edit: { perms: ["rooms.manage"], fields: [req("name"), f("icon")] },
  }),
  resource({
    slug: "room-blocks", title: "Room blocks", group: "Rooms", endpoint: "room-blocks/", perms: ["rooms.view"],
    columns: cols("kind start_date end_date reason"),
    create: { perms: ["rooms.set_status"], fields: [room("room", { required: true }), select("kind", "maintenance out_of_service", { required: true }), req("start_date", { type: "date" }), req("end_date", { type: "date" }), f("reason")] },
    actions: [{ label: "Remove", path: "", method: "DELETE", danger: true, perms: ["rooms.set_status"] }],
  }),
  resource({
    slug: "housekeeping", title: "Housekeeping", group: "Operations", endpoint: "housekeeping/", perms: ["housekeeping.manage", "housekeeping.work"],
    columns: cols("room_number status priority instructions scheduled_for"),
    create: { perms: ["housekeeping.manage"], fields: [room("room", { required: true }), select("priority", PRIORITY), f("instructions", { type: "textarea" })] },
    actions: [
      { label: "Assign", path: "assign/", perms: ["housekeeping.manage"], fields: [staffRef("assignee", { required: true })], show: (r) => r.status !== "done" },
      { label: "Start", path: "start/", show: (r) => ["pending", "assigned"].includes(r.status) },
      { label: "Cleaned", path: "complete/", fields: [f("notes", { type: "textarea" })], show: (r) => r.status === "in_progress" },
      { label: "Inspect", path: "inspect/", perms: ["housekeeping.manage"], fields: [f("passed", { type: "checkbox", default: true }), f("notes", { type: "textarea" })], show: (r) => r.status === "cleaned" },
    ],
  }),
  resource({
    slug: "maintenance", title: "Maintenance", group: "Operations", endpoint: "maintenance/", perms: ["maintenance.manage", "maintenance.work", "maintenance.report"],
    columns: cols("room_number location category description priority status cost"),
    create: { label: "Report fault", fields: [room(), f("location"), select("category", "electrical plumbing air_conditioning furniture equipment structural internet other", { required: true }), req("description", { type: "textarea" }), select("priority", PRIORITY), branch] },
    actions: [
      { label: "Update", path: "update/", perms: ["maintenance.manage"], fields: [staffRef("assignee"), select("priority", PRIORITY), f("scheduled_for", { type: "date" })], show: (r) => !["completed", "cancelled"].includes(r.status) },
      { label: "Start", path: "start/", perms: ["maintenance.manage", "maintenance.work"], show: (r) => ["reported", "assigned"].includes(r.status) },
      { label: "Close", path: "close/", perms: ["maintenance.manage", "maintenance.work"], fields: [req("resolution", { type: "textarea" }), f("cost", { type: "money" }), f("materials")], show: (r) => !["completed", "cancelled"].includes(r.status) },
    ],
  }),
  resource({
    slug: "service-requests", title: "Service requests", group: "Operations", endpoint: "service-requests/", perms: ["orders.manage", "checkin.manage"],
    columns: cols("kind room_number notes source total status"),
    create: { fields: [select("kind", "order housekeeping maintenance amenity reception transport special", { required: true }), room("room", { required: true }), f("notes", { type: "textarea" })] },
    actions: [{ label: "Set status", path: "set-status/", fields: [select("status", "accepted in_progress completed cancelled", { required: true })], show: (r) => !["completed", "cancelled"].includes(r.status) }],
  }),
  resource({
    slug: "services", title: "Services", group: "Operations", endpoint: "services/", perms: ["orders.manage", "restaurant.manage", "settings.manage", "checkin.manage"],
    columns: cols("name category price is_active"),
    create: { perms: ["restaurant.manage", "settings.manage"], fields: [req("name"), select("category", "food room_service laundry transport wellness amenity other"), req("price", { type: "money" }), f("description", { type: "textarea" })] },
    edit: { perms: ["restaurant.manage", "settings.manage"], fields: [req("name"), req("price", { type: "money" }), f("is_active", { type: "checkbox", label: "Active" })] },
  }),
  resource({
    slug: "qr-codes", title: "QR codes", group: "Operations", endpoint: "qr-codes/", perms: ["rooms.manage"],
    columns: [...cols("label kind is_active"), { key: "token", title: "Guest link", render: (r) => `/q/${r.token}` }],
    create: { fields: [select("kind", "room table reception facility", { required: true }), req("label"), room(), branch] },
    actions: [
      { label: "Print", path: "printable/", download: (r) => `qr-${r.label}.pdf`, show: (r) => r.is_active },
      { label: "Deactivate", path: "", method: "DELETE", danger: true, show: (r) => r.is_active },
    ],
  }),
  resource({
    slug: "contact-messages", title: "Website messages", group: "Hotel", endpoint: "contact-messages/", perms: ["settings.manage"],
    columns: cols("name email phone message status created_at"),
    actions: [{ label: "Mark as read", path: "read/", show: (r) => r.status === "new" }],
  }),
  resource({
    slug: "feedback", title: "Feedback", group: "Hotel", endpoint: "feedback/", perms: ["settings.manage"],
    columns: cols("rating category name message status created_at"),
    actions: [{ label: "Mark as read", path: "read/", show: (r) => r.status === "new" }],
  }),
  resource({
    slug: "complaints", title: "Complaints", group: "Guests", endpoint: "complaints/", perms: ["checkin.manage"],
    columns: cols("category description status response created_at"),
    create: { fields: [req("category"), req("description", { type: "textarea" }), branch] },
    actions: [{ label: "Update", path: "update/", fields: [staffRef("assigned_to"), f("response", { type: "textarea" }), f("resolve", { type: "checkbox", label: "Mark resolved" })], show: (r) => r.status !== "resolved" }],
  }),
  resource({
    slug: "lost-items", title: "Lost and found", group: "Guests", endpoint: "lost-items/", perms: ["checkin.manage", "rooms.view", "housekeeping.work", "housekeeping.manage"],
    columns: cols("description location_found status claimant_name created_at"),
    create: { fields: [req("description", { type: "textarea" }), req("location_found"), branch] },
    actions: [{ label: "Update", path: "update/", perms: ["checkin.manage", "housekeeping.manage"], fields: [select("status", "claimed returned disposed", { required: true }), f("claimant_name"), f("claimant_contact")], show: (r) => !["returned", "disposed"].includes(r.status) }],
  }),
  resource({
    slug: "reviews", title: "Reviews", group: "Guests", endpoint: "reviews/", perms: ["website.manage"],
    columns: cols("overall text status response report_count"),
    actions: [{ label: "Moderate", path: "moderate/", fields: [select("status", "approved rejected"), f("response", { type: "textarea" })] }],
  }),
  resource({
    slug: "menu", title: "Menu", group: "Restaurant", endpoint: "menu/", perms: ["restaurant.manage", "orders.manage"],
    columns: cols("category name price is_available"),
    create: { perms: ["restaurant.manage"], fields: [req("category"), req("name"), req("price", { type: "money" }), f("description", { type: "textarea" })] },
    edit: { perms: ["restaurant.manage"], fields: [req("name"), req("price", { type: "money" }), f("is_available", { type: "checkbox", label: "Available" })] },
  }),
  resource({
    slug: "orders", title: "Orders", group: "Restaurant", endpoint: "orders/", perms: ["restaurant.manage", "orders.manage"],
    columns: cols("table total settlement status created_at"),
    create: { fields: [{ name: "items", type: "lines", fields: [ref("item", "menu/", (r) => `${r.name} (${r.price})`), f("quantity", { type: "number" })] }, f("table"), room(), branch] },
    actions: [
      { label: "Set status", path: "set-status/", fields: [select("status", "preparing ready served cancelled", { required: true })], show: (r) => !["served", "cancelled"].includes(r.status) },
      { label: "Take payment", path: "pay/", fields: [select("method", METHOD, { required: true }), f("reference")], show: (r) => r.status !== "cancelled" },
      { label: "Charge to room", path: "charge-to-room/", danger: true, show: (r) => !!r.room && r.status !== "cancelled" },
    ],
  }),
  resource({
    slug: "sale-payments", title: "Sales ledger", group: "Money", endpoint: "sale-payments/", perms: ["payments.view_all", "payments.view_own"],
    columns: cols("number entry amount currency method reason created_at"),
    actions: [
      { label: "Receipt", path: "receipt/", download: (r) => `${r.number}.pdf` },
      { label: "Reverse", path: "reverse/", perms: ["payments.refund"], fields: [req("reason")], show: (r) => r.entry === "payment" },
      { label: "Refund", path: "refund/", perms: ["payments.refund"], fields: [req("amount", { type: "money" }), req("reason"), select("method", METHOD), f("reference")], show: (r) => r.entry === "payment" },
    ],
  }),
  resource({
    slug: "payments", title: "Booking payments", group: "Money", endpoint: "payments/", perms: ["payments.view_all", "payments.view_own"],
    columns: cols("reference booking method amount currency status needs_review review_note review_resolution created_at"),
    actions: [
      { label: "Receipt", path: "receipt/", download: (r) => `${r.reference}.pdf`, show: (r) => !!r.receipt_id },
      { label: "Mark reviewed", path: "resolve-review/", perms: ["payments.refund"], fields: [req("resolution", { label: "What was done about it?", type: "textarea", help: "This only records your decision. Refunds are made from the booking." })], show: (r) => r.needs_review },
    ],
  }),
  resource({
    slug: "invoices", title: "Invoices and credit notes", group: "Money", endpoint: "invoices/", perms: ["accounting.view", "reservations.view"],
    columns: cols("number kind booking guest currency total tax_amount outstanding credits reason fiscal_reference created_at"),
    actions: [
      { label: "PDF", path: "download/", download: (r) => `${r.number}.pdf` },
      { label: "Credit note", path: "credit/", perms: ["payments.refund"], fields: [req("amount", { type: "money" }), req("reason", { help: "A credit note moves no money. Refunds are made from the booking." })], show: (r) => r.kind === "invoice" && Number(r.outstanding) > 0 },
      { label: "Debit note", path: "debit/", perms: ["payments.refund"], fields: [req("amount", { type: "money" }), req("reason", { help: "For an amount that was under-charged. It moves no money." })], show: (r) => r.kind === "invoice" && Number(r.outstanding) > 0 },
      { label: "Refund", path: "refund/", perms: ["payments.refund"], fields: [req("amount", { type: "money" }), select("method", METHOD, { required: true }), req("reason"), f("reference", { help: "Needed unless paid in cash." })], show: (r) => r.kind === "credit_note" },
      { label: "Record fiscal number", path: "fiscal-reference/", perms: ["accounting.view", "payments.refund"], fields: [req("reference", { label: "Cash register invoice number" })], show: (r) => !r.fiscal_reference },
      { label: "Issue replacement", path: "reissue/", perms: ["payments.refund"], show: (r) => r.kind === "invoice" && Number(r.total) > 0 && Number(r.outstanding) === 0 },
    ],
  }),
  resource({
    slug: "refund-payouts", title: "Mobile money refunds", group: "Money", endpoint: "refund-payouts/", perms: ["payments.refund", "payments.view_all"],
    columns: cols("booking amount currency phone status failure_code created_at"),
    create: { perms: ["payments.refund"], label: "Request refund", fields: [ref("reservation", "reservations/", (r) => `${r.reference} ${r.guest_name}`, { required: true }), req("amount", { type: "money", help: "Only money received through Monime can be sent back." }), { name: "provider_id", label: "Network", type: "select", required: true, options: [{ value: "m17", label: "Orange Money (m17)" }, { value: "m18", label: "Monime provider m18" }] }, req("phone", { help: "+232 followed by 8 digits" }), req("reason")] },
    actions: [
      { label: "Approve and send", path: "approve/", danger: true, perms: ["payments.refund"], show: (r) => r.status === "requested" },
      { label: "Cancel", path: "cancel/", perms: ["payments.refund"], show: (r) => r.status === "requested" },
      { label: "Check status", path: "sync/", perms: ["payments.refund"], show: (r) => ["sending", "processing"].includes(r.status) },
      { label: "Link payout", path: "link/", perms: ["payments.refund"], fields: [req("provider_payout_id")], show: (r) => r.status === "sending" && !r.provider_payout_id },
    ],
  }),
  resource({
    slug: "fixed-assets", title: "Fixed assets", group: "Money", endpoint: "fixed-assets/", perms: ["accounting.view"],
    columns: cols("name category cost book_value acquired_on useful_life_months disposed_on"),
    create: { fields: [req("name"), select("category", "building furniture equipment vehicle computers other", { required: true }), req("cost", { type: "money" }), f("salvage_value", { type: "money", help: "What it should still be worth at the end of its life." }), req("acquired_on", { type: "date" }), req("useful_life_months", { type: "number" }), ref("branch", "branches/", undefined, { help: "Empty means hotel-wide." })] },
    actions: [{ label: "Dispose", path: "dispose/", fields: [req("disposed_on", { type: "date" }), f("proceeds", { type: "money" }), req("reason")], show: (r) => !r.disposed_on }],
  }),
  resource({
    slug: "expenses", title: "Expenses", group: "Money", endpoint: "expenses/", perms: ["accounting.view"],
    columns: cols("incurred_on category description amount void_reason"),
    create: { fields: [select("category", "rent utilities marketing insurance taxes_and_fees bank_charges transport professional_services software other", { required: true }), req("description"), req("amount", { type: "money" }), req("incurred_on", { type: "date" }), ref("branch", "branches/", undefined, { help: "Empty means hotel-wide." })] },
    actions: [{ label: "Void", path: "void/", fields: [req("reason")], show: (r) => !r.voided_at }],
  }),
  resource({
    slug: "rate-rules", title: "Seasonal and weekend rates", group: "Pricing", endpoint: "rate-rules/", perms: ["website.manage", "reservations.manage"],
    columns: cols("name kind start_date end_date min_nights min_occupancy_percent adjustment value priority is_active"),
    create: { perms: ["website.manage"], fields: [req("name"), select("kind", "season weekend holiday long_stay occupancy", { required: true, default: "season" }), category("category", { help: "Empty applies to every category." }), f("start_date", { type: "date" }), f("end_date", { type: "date" }), f("weekdays", { type: "weekdays" }), f("min_nights", { type: "number", help: "Only for stays at least this long." }), f("min_occupancy_percent", { type: "number", help: "Only on nights when the category is already this full." }), select("adjustment", "percent amount price", { required: true, help: "Percent and amount change the base price (negative lowers it); price replaces it." }), req("value", { type: "money" }), f("priority", { type: "number", help: "The highest priority wins; rules never stack." })] },
    edit: { perms: ["website.manage"], fields: [req("name"), req("value", { type: "money" }), f("priority", { type: "number" }), f("is_active", { type: "checkbox", label: "Active" })] },
  }),
  resource({
    slug: "corporate-accounts", title: "Corporate accounts", group: "Pricing", endpoint: "corporate-accounts/", perms: ["website.manage", "reservations.manage"],
    columns: cols("name discount_percent contact_name email is_active"),
    create: { perms: ["website.manage"], fields: [req("name"), req("discount_percent", { type: "money" }), f("contact_name"), f("email", { type: "email" }), f("phone"), f("address"), f("tax_number", { label: "Tax registration number" })] },
    edit: { perms: ["website.manage"], fields: [req("name"), req("discount_percent", { type: "money" }), f("is_active", { type: "checkbox", label: "Active" }), f("address"), f("tax_number", { label: "Tax registration number" })] },
  }),
  resource({
    slug: "packages", title: "Packages", group: "Pricing", endpoint: "packages/", perms: ["website.manage", "reservations.manage"],
    columns: cols("name price room_discount_percent min_nights is_active"),
    create: { perms: ["website.manage"], fields: [req("name"), f("description", { type: "textarea" }), f("price", { type: "money", label: "Price per stay" }), f("room_discount_percent", { type: "money" }), f("min_nights", { type: "number" }), { name: "items", type: "lines", label: "Included services", fields: [ref("service", "services/"), f("quantity", { type: "number" })] }] },
    edit: { perms: ["website.manage"], fields: [req("name"), f("price", { type: "money" }), f("room_discount_percent", { type: "money" }), f("is_active", { type: "checkbox", label: "Active" })] },
  }),
  resource({
    slug: "promotions", title: "Promo codes", group: "Pricing", endpoint: "promotions/", perms: ["website.manage", "reservations.manage"],
    columns: cols("name code kind value valid_from valid_to times_used is_active"),
    create: { perms: ["website.manage"], fields: [req("name"), req("code"), select("kind", "percent fixed", { required: true }), req("value", { type: "money" }), req("valid_from", { type: "date" }), req("valid_to", { type: "date" }), f("min_nights", { type: "number" }), f("usage_limit", { type: "number" }), f("show_on_website", { type: "checkbox" })] },
  }),
  resource({
    slug: "venues", title: "Event venues", group: "Events", endpoint: "venues/", perms: ["events.manage"],
    columns: cols("name capacity price_per_day is_active"),
    create: { fields: [req("name"), req("capacity", { type: "number" }), req("price_per_day", { type: "money" }), f("description", { type: "textarea" }), branch] },
  }),
  resource({
    slug: "event-inquiries", title: "Event inquiries", group: "Events", endpoint: "event-inquiries/", perms: ["events.manage"],
    columns: cols("name event_type expected_date expected_guests status quoted_amount"),
    actions: [{ label: "Quote", path: "quote/", fields: [req("quoted_amount", { type: "money" }), f("quote_notes", { type: "textarea" })] }],
  }),
  resource({
    slug: "events", title: "Event bookings", group: "Events", endpoint: "events/", perms: ["events.manage"],
    columns: cols("title client_name start_date end_date amount paid balance status"),
    create: { fields: [ref("venue", "venues/", undefined, { required: true }), req("title"), req("client_name"), f("client_email", { type: "email" }), f("client_phone"), req("start_date", { type: "date" }), req("end_date", { type: "date" }), req("guests", { type: "number" }), f("amount", { type: "money", help: "Empty uses the venue day rate." })] },
    actions: [
      { label: "Set status", path: "set-status/", fields: [select("status", "confirmed completed cancelled", { required: true })] },
      { label: "Take payment", path: "payments/", fields: [req("amount", { type: "money" }), select("method", METHOD, { required: true }), f("reference")] },
    ],
  }),
  resource({
    slug: "inventory", title: "Inventory", group: "Stock", endpoint: "inventory-items/", perms: ["inventory.manage", "inventory.request"],
    columns: cols("name category quantity unit min_level low_stock"),
    create: { perms: ["inventory.manage"], fields: [req("name"), select("category", "food beverages cleaning toiletries guest_amenities maintenance furniture equipment office other", { required: true }), f("unit"), f("min_level", { type: "money" }), branch] },
    actions: [{ label: "Stock movement", path: "movements/", perms: ["inventory.manage"], fields: [select("kind", "received issued damaged expired adjustment", { required: true }), req("quantity", { type: "money" }), f("reason")] }],
  }),
  resource({
    slug: "suppliers", title: "Suppliers", group: "Stock", endpoint: "suppliers/", perms: ["inventory.manage"],
    columns: cols("name category contact_name phone balance is_active"),
    create: { fields: [req("name"), f("category"), f("contact_name"), f("phone"), f("email", { type: "email" })] },
  }),
  resource({
    slug: "purchases", title: "Purchases", group: "Stock", endpoint: "purchases/", perms: ["inventory.manage", "inventory.request", "accounting.view"],
    columns: cols("status total paid outstanding invoice_number created_at"),
    create: { label: "Request purchase", fields: [ref("supplier", "suppliers/", undefined, { required: true }), { name: "lines", type: "lines", fields: [ref("item", "inventory-items/"), f("quantity", { type: "money" }), f("unit_cost", { type: "money" })] }, branch] },
    actions: [
      { label: "Approve", path: "decide/", body: { approve: true }, perms: ["inventory.manage"], show: (r) => r.status === "requested" },
      { label: "Reject", path: "decide/", body: { approve: false }, danger: true, perms: ["inventory.manage"], show: (r) => r.status === "requested" },
      { label: "Pay supplier", path: "pay/", perms: ["accounting.view", "inventory.manage"], fields: [req("amount", { type: "money" }), select("method", METHOD, { required: true }), f("reference")], show: (r) => Number(r.outstanding) > 0 },
    ],
  }),
  resource({
    slug: "staff", title: "Staff accounts", group: "People", endpoint: "staff/", perms: ["staff.manage"],
    columns: [...cols("full_name email"), { key: "roles", render: (r) => (r.roles ?? [r.role]).filter(Boolean).map((code: string) => label(code)).join(", ") }, ...cols("is_active must_change_password")],
    create: { label: "Invite", fields: [req("full_name"), req("email", { type: "email" }), f("phone"), ref("role", "roles/", undefined, { required: true, valueKey: "code" }),
      f("extra_roles", { type: "multiref", endpoint: "roles/", valueKey: "code", label: "Other roles they can switch to" }), branch] },
    actions: [
      { label: "Change roles", path: "roles/", initial: (r) => ({ roles: r.roles }),
        fields: [f("roles", { type: "multiref", endpoint: "roles/", valueKey: "code", required: true, help: "They work in one of these at a time and switch between them." })] },
      { label: "Resend invitation", path: "resend-invitation/", show: (r) => r.must_change_password },
      { label: "Reset two-step", path: "reset-two-step/", danger: true, show: (r) => r.mfa_enabled },
      { label: "Deactivate", path: "deactivate/", danger: true, show: (r) => r.is_active },
      { label: "Reactivate", path: "reactivate/", show: (r) => !r.is_active && !r.must_change_password },
    ],
  }),
  resource({
    slug: "employees", title: "Employee records", group: "People", endpoint: "employees/", perms: ["staff.manage"],
    columns: cols("employee_number name job_title hire_date end_date"),
    create: { fields: [staffRef("user", { required: true }), req("employee_number"), f("job_title"), req("hire_date", { type: "date" }), ref("department", "departments/"), f("rest_days", { help: "Like tue,wed. Empty uses the hotel's rest days." })] },
    edit: { fields: [f("job_title"), f("rest_days", { help: "Like tue,wed, or none. Empty uses the hotel's rest days." })] },
  }),
  resource({
    slug: "departments", title: "Departments", group: "People", endpoint: "departments/", perms: ["staff.manage"],
    columns: cols("name"),
    create: { fields: [req("name")] },
    edit: { fields: [req("name")] },
  }),
  resource({
    slug: "roles", title: "Roles", group: "People", endpoint: "roles/", perms: ["roles.manage"],
    columns: [...cols("name is_system require_two_step"), { key: "permissions", render: (r) => `${r.permissions.length} permission(s)` }],
    create: { fields: [req("name"), { name: "permissions", type: "checks", endpoint: "role-permissions/", default: [] }] },
    edit: { fields: [req("name"), { name: "permissions", type: "checks", endpoint: "role-permissions/" }], show: (r) => !r.is_system },
    actions: [
      { label: "Require two-step", path: "two-step/", body: { required: true }, perms: ["roles.manage"], show: (r) => !r.require_two_step },
      { label: "Stop requiring", path: "two-step/", body: { required: false }, perms: ["roles.manage"], show: (r) => r.require_two_step },
      { label: "Delete", path: "", method: "DELETE", danger: true, show: (r) => !r.is_system },
    ],
  }),
  resource({
    slug: "rota", title: "Staff rota", group: "People", endpoint: "rota/", perms: ["staff.manage"],
    columns: cols("date name start_time end_time hours on_leave note"),
    create: { label: "Add shift", fields: [ref("employee", "employees/", (r) => `${r.employee_number} ${r.name}`, { required: true }), req("date", { type: "date" }), req("start_time", { type: "time" }), req("end_time", { type: "time", help: "An earlier time than the start means the next day." }), f("note")] },
    actions: [{ label: "Remove", path: "", method: "DELETE", danger: true }],
  }),
  resource({
    slug: "holidays", title: "Public holidays", group: "People", endpoint: "holidays/", perms: ["staff.manage"],
    columns: cols("date name"),
    create: { label: "Add holiday", fields: [req("date", { type: "date" }), req("name")] },
    actions: [{ label: "Remove", path: "", method: "DELETE", danger: true }],
  }),
  resource({
    slug: "performance-reviews", title: "Performance reviews", group: "People", endpoint: "performance-reviews/", perms: ["staff.manage"],
    columns: cols("name period_start period_end quality punctuality teamwork guest_service overall comments goals acknowledged_at employee_comment"),
    create: { label: "New review", fields: [ref("employee", "employees/", (r) => `${r.employee_number} ${r.name}`, { required: true }), req("period_start", { type: "date" }), req("period_end", { type: "date" }), ...["quality", "punctuality", "teamwork", "guest_service"].map((name) => select(name, "1 2 3 4 5", { required: true, help: "1 poor, 5 excellent" })), f("comments", { type: "textarea" }), f("goals", { type: "textarea" })] },
    actions: [{ label: "Remove", path: "", method: "DELETE", danger: true, show: (r) => !r.acknowledged_at }],
  }),
  resource({
    slug: "attendance", title: "Attendance", group: "People", endpoint: "attendance/", perms: ["staff.manage"],
    columns: cols("name clock_in clock_out"),
  }),
  resource({
    slug: "salaries", title: "Salaries", group: "People", endpoint: "salaries/", perms: ["payroll.manage", "payroll.view_all"],
    columns: [...cols("name effective_from basic"), { key: "components", render: (r) => r.components.map((c: Row) => `${c.name} ${c.value}${c.calc === "percent" ? "%" : ""}`).join(", ") }],
    create: { perms: ["payroll.manage"], label: "Set salary", fields: [ref("employee", "employees/", (r) => `${r.employee_number} ${r.name}`, { required: true }), req("effective_from", { type: "date" }), req("basic", { type: "money" }), { name: "components", type: "lines", fields: [f("name"), select("kind", "earning deduction"), select("calc", "fixed percent"), f("value", { type: "money" })] }] },
  }),
  resource({
    slug: "payslips", title: "Payslips", group: "People", endpoint: "payslips/", perms: ["payroll.manage", "payroll.view_all"],
    columns: cols("name year month net currency paid_at payment_method"),
    actions: [
      { label: "PDF", path: "pdf/", download: (r) => `payslip-${r.name}-${r.year}-${r.month}.pdf` },
      { label: "Record payment", path: "pay/", perms: ["payroll.manage"], fields: [select("method", "cash mobile_money bank_transfer", { required: true }), f("reference")], show: (r) => !r.paid_at },
    ],
  }),
  resource({
    slug: "leave", title: "Leave requests", group: "People", endpoint: "leave-requests/", perms: ["staff.manage"],
    columns: cols("name kind start_date end_date reason status"),
    actions: [
      { label: "Approve", path: "decide/", body: { approve: true }, show: (r) => r.status === "pending" },
      { label: "Reject", path: "decide/", body: { approve: false }, danger: true, show: (r) => r.status === "pending" },
    ],
  }),
  resource({
    slug: "payroll", title: "Payroll", group: "People", endpoint: "payroll-periods/", perms: ["payroll.manage", "payroll.view_all"],
    columns: [...cols("year month status approved_at"), { key: "payslips", render: (r) => (Array.isArray(r.payslips) ? r.payslips.length : r.payslips) }],
    create: { perms: ["payroll.manage"], fields: [req("year", { type: "number" }), req("month", { type: "number" })] },
    actions: [
      { label: "Add adjustment", path: "adjustments/", perms: ["payroll.manage"], fields: [ref("employee", "employees/", (r) => `${r.employee_number} ${r.name}`, { required: true }), req("name"), select("kind", "earning deduction", { required: true }), req("amount", { type: "money" })], show: (r) => r.status === "draft" },
      { label: "Recalculate", path: "regenerate/", perms: ["payroll.manage"], show: (r) => r.status === "draft" },
      { label: "Submit", path: "submit/", perms: ["payroll.manage"], show: (r) => r.status === "draft" },
      { label: "Approve", path: "decide/", body: { approve: true }, perms: ["payroll.manage"], show: (r) => r.status === "submitted" },
      { label: "Send back", path: "decide/", body: { approve: false }, perms: ["payroll.manage"], show: (r) => r.status === "submitted" },
    ],
  }),
  resource({
    slug: "branches", title: "Branches", group: "Hotel", endpoint: "branches/", perms: ["branches.manage"],
    columns: cols("name code city phone is_main is_active"),
    create: { fields: [req("name"), req("code"), f("address"), f("city"), f("phone"), f("email", { type: "email" })] },
    edit: { fields: [req("name"), f("address"), f("city"), f("phone"), f("is_active", { type: "checkbox", label: "Active" })] },
  }),
  resource({
    slug: "hotels", title: "Hotels", group: "Platform", endpoint: "tenants/", perms: ["platform"],
    columns: [
      { key: "name", render: (r) => <a className="link" href={`/hotels/${r.slug}`} target="_blank" rel="noreferrer">{r.name}</a> },
      ...cols("slug city country status created_at"),
      { key: "details", title: "Details", render: (r) => <Link className="link" to={`/app/hotel-overview/${r.id}`}>Overview</Link> },
      { key: "website", title: "Website", render: (r) => <a className="link" href={`/hotels/${r.slug}`} target="_blank" rel="noreferrer">Visit website</a> },
    ],
    create: { label: "Onboard hotel", fields: [ref("plan", "platform/plans/", (r) => `${r.name} (${r.currency} ${r.price})`, { help: "Starts the free trial. Leave empty to set a plan later." }), req("name"), f("slug", { help: "Used in the web address. Empty derives it from the name." }), select("category", "hotel hostel resort guest_house lodge apartment other"), f("logo", { type: "file", help: "JPEG, PNG or WebP, up to 5 MB. Without one, the hotel's first letters stand in." }), f("primary_color", { type: "color", default: "#0f4c81", help: "Buttons, headings and backgrounds across the hotel's website and system." }), f("secondary_color", { type: "color", default: "#f2a900", help: "Accents and highlights." }), req("country"), req("city"), req("address"), f("currency", { type: "select", options: "SLE USD EUR GBP NGN GHS GMD LRD GNF XOF KES UGX TZS ZAR".split(" "), default: "SLE", help: "Every price and payment for this company is in this currency. Online payments support SLE and USD." }), f("timezone", { default: "Africa/Freetown" }), f("contact_email", { type: "email" }), f("contact_phone"), f("whatsapp_number"), req("admin_name"), req("admin_email", { type: "email" })] },
    edit: { fields: [req("name"), select("category", "hotel hostel resort guest_house lodge apartment other"), f("description", { type: "textarea" }), f("logo", { type: "file", help: "Leave empty to keep the current logo." }), f("primary_color", { type: "color" }), f("secondary_color", { type: "color" }), f("country"), f("city"), f("address"), f("currency", { type: "select", options: "SLE USD EUR GBP NGN GHS GMD LRD GNF XOF KES UGX TZS ZAR".split(" ") }), f("timezone"), f("contact_email", { type: "email" }), f("contact_phone"), f("whatsapp_number")] },
    actions: [
      { label: "Payment account", path: "payment-account/", initial: (r) => ({
        financial_account_id: r.settings?.monime_financial_account_id ?? "",
        payouts_enabled: !!r.settings?.monime_payouts_enabled,
        withdrawals_enabled: !!r.settings?.monime_withdrawals_enabled,
      }), fields: [
        f("financial_account_id", { label: "Monime financial account ID", help: "This hotel's own account. Never shared with another hotel." }),
        f("payouts_enabled", { type: "checkbox", label: "Hotel may send refunds from it" }),
        f("withdrawals_enabled", { type: "checkbox", label: "Hotel owner may withdraw from it" }),
      ] },
      { label: "Own Monime space", path: "monime-credentials/", fields: [
        req("space_id", { label: "Monime space ID" }), req("access_token", { type: "password", label: "Access token", help: "Stored encrypted and never shown again. Saving again replaces it (rotation)." }),
        req("webhook_secret", { type: "password", label: "Webhook secret", help: "In Monime, send this hotel's webhooks to /api/v1/webhooks/monime/<the hotel's slug>/ on this system's address." })] },
      { label: "Check Monime credentials", path: "monime-credentials/check/" },
      { label: "Use the shared Monime account", path: "monime-credentials/", method: "DELETE", danger: true },
      { label: "Suspend", path: "suspend/", danger: true, show: (r) => r.status === "active", fields: [req("reason", { help: "Kept privately. Visitors are never told why." })] },
      { label: "Activate", path: "activate/", show: (r) => r.status !== "active" },
      { label: "Delete", path: "delete/", danger: true, fields: [req("reason", { help: "The hotel is closed to everyone and removed from this list. Its records are kept and it can be restored." })] },
      { label: "History", path: "history/", download: (r) => `${r.slug}-status-history.json` },
    ],
  }),
  resource({
    slug: "deleted-hotels", title: "Deleted hotels", group: "Platform", endpoint: "platform/deleted-hotels/", perms: ["platform"],
    columns: cols("name slug city deleted_at") .map((c) => c.key === "deleted_at" ? { key: "deleted_at", title: "Deleted" } : c),
    actions: [{ label: "Restore", path: "restore/" },
      { label: "Erase permanently", path: "purge/", danger: true, fields: [
        req("reason", { help: "Kept in the audit log." }), req("password", { type: "password", label: "Your password", help: "Super administrators only. Confirms it is you." }),
        req("confirm_slug", { label: "Type the hotel's web code to confirm", help: "Only for hotels deleted more than 30 days ago. Personal details are erased for good; invoices, payments and the audit log are kept. This cannot be undone." })] }],
  }),
  resource({
    slug: "platform-admins", title: "Platform team", group: "Platform", endpoint: "platform/admins/", perms: ["platform"],
    columns: cols("email full_name platform_role is_active"),
    edit: { fields: [select("platform_role", "super admin finance support", { help: "super: everything. admin: everything except taking money out. finance: billing and withdrawals. support: read only." })] },
  }),
  resource({
    slug: "plans", title: "Pricing plans", group: "Platform", endpoint: "platform/plans/", perms: ["platform"],
    columns: [...cols("name price currency interval"), { key: "limits", title: "Limits", render: (r) => `${r.max_rooms ?? "∞"} rooms · ${r.max_branches ?? "∞"} branches · ${r.max_staff ?? "∞"} staff · ${r.max_storage_mb ?? "∞"} MB` }, ...cols("hotels status"), { key: "subs", title: "Subscribers", render: (r) => <Link className="link" to={`/app/plan-subscribers/${r.id}`}>View hotels</Link> }],
    create: { label: "New plan", fields: PLAN_FIELDS },
    edit: { fields: PLAN_FIELDS.filter((x) => !["code", "price", "currency", "interval"].includes(x.name)) },
    actions: [
      { label: "Change price", path: "change-price/", show: (r) => r.status !== "archived", initial: (r) => ({ price: r.price }), fields: [
        req("price", { type: "money" }), req("reason", { help: "Kept with the price history." }), f("effective_date", { type: "date", help: "Empty means today." }),
        f("apply_to_existing", { type: "checkbox", label: "Also raise it for hotels already on this plan, at their next renewal (they are emailed first)" }),
        f("confirm", { type: "checkbox", label: "I confirm hotels on this plan will be told of the new price" })] },
      { label: "Activate", path: "activate/", show: (r) => r.status === "inactive" },
      { label: "Deactivate", path: "deactivate/", show: (r) => r.status === "active" },
      { label: "Archive", path: "archive/", danger: true, show: (r) => r.status !== "archived" },
      { label: "Restore", path: "restore/", show: (r) => r.status === "archived" },
      { label: "Delete", path: "", method: "DELETE", danger: true, show: (r) => !r.hotels },
    ],
  }),
  resource({
    slug: "subscriptions", title: "Hotel subscriptions", group: "Platform", endpoint: "platform/subscriptions/", perms: ["platform"],
    columns: [...cols("hotel plan_name status period_end price currency"),
      { key: "usage", title: "Usage", render: (r) => `${r.usage.rooms}/${r.limits.rooms ?? "∞"} rooms · ${r.usage.branches}/${r.limits.branches ?? "∞"} branches · ${r.usage.staff}/${r.limits.staff ?? "∞"} staff` },
      { key: "unpaid", title: "Unpaid" }],
    create: { label: "Put a hotel on a plan", fields: [ref("tenant", "tenants/", undefined, { required: true }), ref("plan", "platform/plans/", undefined, { required: true }), f("price_override", { type: "money", help: "Only for a price agreed with this hotel. Empty uses the plan's price." }), f("notes")] },
    edit: { fields: [ref("plan", "platform/plans/", undefined, { required: true }), f("price_override", { type: "money", help: "Empty uses the plan's price." }), f("notes")] },
    actions: [
      { label: "Cancel at period end", path: "cancel/", danger: true, show: (r) => !r.cancel_at_period_end && r.status !== "cancelled" },
      { label: "Resume", path: "resume/", show: (r) => r.cancel_at_period_end || ["cancelled", "suspended", "past_due"].includes(r.status) },
    ],
  }),
  resource({
    slug: "subscription-payments", title: "Subscription payments", group: "Platform", endpoint: "platform/subscription-payments/", perms: ["platform"],
    columns: cols("reference hotel invoice_number amount currency status created_at"),
  }),
  resource({
    slug: "billing-invoices", title: "Hotel invoices", group: "Platform", endpoint: "platform/billing-invoices/", perms: ["platform"],
    columns: cols("number hotel description amount currency status due_on paid_at"),
    create: { label: "New invoice", fields: [ref("tenant", "tenants/", undefined, { required: true }), req("description"), req("amount", { type: "money" }), f("due_on", { type: "date", help: "Empty gives 7 days." })] },
    actions: [
      { label: "Email to hotel", path: "send/", show: (r) => !["paid", "void"].includes(r.status) },
      { label: "Record payment", path: "mark-paid/", show: (r) => !["paid", "void"].includes(r.status), fields: [select("method", "bank_transfer mobile_money cash other"), f("reference", { help: "The transfer or receipt number." })] },
      { label: "Download PDF", path: "pdf/", download: (r) => `${r.number}.pdf` },
      { label: "Void", path: "void/", danger: true, show: (r) => r.status !== "paid" && r.status !== "void" },
    ],
  }),
  resource({
    slug: "platform-contact", title: "Website messages", group: "Platform", endpoint: "platform/contact-messages/", perms: ["platform"],
    columns: cols("name email phone message status created_at"),
    actions: [{ label: "Mark as read", path: "read/", show: (r) => r.status === "new" }],
  }),
  resource({
    slug: "platform-feedback", title: "Feedback", group: "Platform", endpoint: "platform/feedback/", perms: ["platform"],
    columns: cols("hotel rating category name message status created_at"),
    actions: [{ label: "Mark as read", path: "read/", show: (r) => r.status === "new" }],
  }),
  resource({
    slug: "backups", title: "Backups", group: "Platform", endpoint: "platform/backups/", perms: ["platform"],
    columns: cols("scope status storage size created_at verified_ok error"),
    create: { label: "Run backup", fields: [select("scope", "platform tenant", { required: true, default: "platform" }), ref("tenant", "tenants/", undefined, { help: "Only for a single-hotel backup." })] },
    actions: [{ label: "Verify", path: "verify/", show: (r) => r.status === "completed" }],
  }),
];
