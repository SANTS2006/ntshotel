/** The hotel's branding, operating options and cancellation policy. */
import { useEffect, useState } from "react";
import { setBrand, useBrand } from "../components/Brand";
import { api, type Row } from "../lib/api";
import { ErrorNote, Form, Notice, PageHeader, Section, Skeleton, Tabs, useData, type Field } from "../components/ui";
import { Policies } from "./Office";

const PROFILE: Field[] = [
  { name: "name", required: true, label: "Hotel name" },
  { name: "description", type: "textarea" },
  { name: "logo", type: "file", help: "JPEG, PNG or WebP, up to 5 MB. Leave empty to keep the current logo." },
  { name: "primary_color", type: "color", default: "#0f4c81", help: "Buttons, headings and backgrounds across your website and system." },
  { name: "secondary_color", type: "color", default: "#f2a900", help: "Accents and highlights." },
  { name: "currency", type: "select", options: "SLE USD EUR GBP NGN GHS GMD LRD GNF XOF KES UGX TZS ZAR".split(" "), default: "SLE", help: "The currency of every price and payment. It cannot change once payments exist." },
  { name: "address" },
  { name: "city" },
  { name: "contact_email", type: "email" },
  { name: "contact_phone" },
  { name: "whatsapp_number" },
];

const OPTIONS: Field[] = [
  { name: "tax_rate_percent", type: "money", label: "Tax on bookings (%)" },
  { name: "income_tax_rate_percent", type: "money", label: "Income tax estimate in profit and loss (%)", help: "0 leaves it out." },
  { name: "deposit_percent", type: "money", label: "Online deposit (%)" },
  { name: "check_in_time", label: "Check-in time (HH:MM)" },
  { name: "check_out_time", label: "Check-out time (HH:MM)" },
  { name: "reminder_days_before", type: "number", label: "Remind guests this many days before arrival", help: "0 sends no reminder." },
  { name: "check_in_reminder", type: "checkbox", label: "Email guests on the day they arrive" },
  { name: "check_out_reminder", type: "checkbox", label: "Email guests on the day they leave" },
  { name: "guest_data_retention_months", type: "number", label: "Remove guest details after (months without a stay)", help: "0 keeps them. Otherwise 6 or more. Cannot be undone." },
  { name: "late_checkout_fee", type: "money" },
  { name: "early_checkin", type: "checkbox", label: "Allow check-in before the arrival date" },
  { name: "housekeeping_inspection_required", type: "checkbox", label: "Rooms need inspection after cleaning" },
  { name: "restaurant_enabled", type: "checkbox", label: "Restaurant" },
  { name: "online_payments_enabled", type: "checkbox", label: "Online payments" },
  { name: "booking_payment_options", type: "checks", label: "Ways guests may pay online",
    options: ["pay_at_hotel", "deposit", "full", "non_refundable"],
    help: "Tick none to keep paying online, in full or the deposit. All but pay at hotel need online payments." },
  { name: "non_refundable_discount_percent", type: "money", label: "Saving for a non-refundable booking (%)" },
  { name: "guest_changes_enabled", type: "checkbox", label: "Guests may change their own bookings" },
  { name: "annual_leave_days", type: "number", label: "Annual leave per year (days)", help: "Working days. 0 means no limit." },
  { name: "sick_leave_days", type: "number", label: "Sick leave per year (days)", help: "0 means no limit." },
  { name: "leave_rest_days", label: "Weekly rest days", help: "Not counted as leave. Like sat,sun, or none." },
  { name: "tax_registration_number", help: "Printed on invoices." },
  { name: "invoice_prefix", help: "Invoice numbers look like INV-000001." },
  { name: "notify_sms", type: "checkbox", label: "Offer notifications by SMS (Brevo charges per message)" },
  { name: "notify_whatsapp", type: "checkbox", label: "Offer notifications by WhatsApp (needs SMS too)" },
];

const pick = (...names: string[]) => names.map((n) => OPTIONS.find((f) => f.name === n)!);

/** The operating options in groups that belong together. Each group saves only its own fields. */
const GROUPS = [
  { id: "money", tab: "operations", title: "Tax and invoices", text: "What is added to bookings and printed on invoices.",
    fields: pick("tax_rate_percent", "income_tax_rate_percent", "tax_registration_number", "invoice_prefix") },
  { id: "stay", tab: "operations", title: "Stays and rooms", text: "Arrival and departure rules, housekeeping and the restaurant.",
    fields: pick("check_in_time", "check_out_time", "late_checkout_fee", "early_checkin", "housekeeping_inspection_required", "restaurant_enabled") },
  { id: "online", tab: "booking", title: "Online booking and payment", text: "How guests book and pay on your website.",
    fields: pick("online_payments_enabled", "deposit_percent", "booking_payment_options", "non_refundable_discount_percent", "guest_changes_enabled") },
  { id: "guests", tab: "booking", title: "Reminders and guest data", text: "Emails around a stay, and how long details are kept.",
    fields: pick("reminder_days_before", "check_in_reminder", "check_out_reminder", "guest_data_retention_months") },
  { id: "team", tab: "team", title: "Staff and leave", text: "Leave allowances and how staff sign in.",
    fields: pick("annual_leave_days", "sick_leave_days", "leave_rest_days") },
  { id: "messages", tab: "team", title: "Text messages", text: "Paid channels, off until you switch them on.",
    fields: pick("notify_sms", "notify_whatsapp") },
];

const TABS = [
  { value: "profile", label: "Branding and contact" }, { value: "operations", label: "Operations" },
  { value: "booking", label: "Booking and guests" }, { value: "team", label: "Team and messages" },
  { value: "policy", label: "Cancellation policy" },
];

export function Settings() {
  const { data, error, reload } = useData<Row>("hotel/settings/");
  const [saved, setSaved] = useState("");
  const [tab, setTab] = useState("profile");
  const brand = useBrand();
  const save = (section: string) => async (values: Row) => {
    setSaved("");
    await api("hotel/settings/", { method: "PATCH", body: values });
    setSaved(section);
    reload();
  };

  return (
    <>
      <PageHeader title="Hotel settings" description="Your identity, how you operate and the rules guests agree to." />
      <Tabs label="Settings" tabs={TABS} value={tab} onChange={(t) => (setTab(t), setSaved(""))} />
      <div className="mt-6">
        {tab === "policy" ? <Policies /> : !data ? (error ? <ErrorNote message={error} /> : <Skeleton />) : tab === "profile" ? (
          <Section title="Branding and contact" description="Shown on your website, invoices and emails. The colours theme your public pages.">
            <div className="flex items-center gap-4">
              {data.logo && <img src={data.logo} alt="Current logo" className="size-16 rounded-xl border border-line object-cover" />}
              {[data.primary_color, data.secondary_color].filter(Boolean).map((c) => <span key={c} title={c} className="size-8 rounded-full border border-line" style={{ background: c }} />)}
            </div>
            {saved === "profile" && <Notice>Saved.</Notice>}
            <Form submit="Save branding" initial={data} fields={PROFILE} onSubmit={save("profile")} />
          </Section>
        ) : GROUPS.filter((g) => g.tab === tab).map((g) => (
          <Section key={g.id} title={g.title} description={g.text}>
            {saved === g.id && <Notice>Saved.</Notice>}
            <Form submit="Save options" initial={data} fields={g.fields} onSubmit={save(g.id)} />
          </Section>
        ))}
      </div>
    </>
  );
}
