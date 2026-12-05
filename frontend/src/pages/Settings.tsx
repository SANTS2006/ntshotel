/** The hotel's branding, operating options and cancellation policy. */
import { useState } from "react";
import { api, type Row } from "../lib/api";
import { ErrorNote, Form, Notice, PageHeader, Spinner, useData, type Field } from "../components/ui";
import { Policies } from "./Office";

const PROFILE: Field[] = [
  { name: "name", required: true, label: "Hotel name" },
  { name: "description", type: "textarea" },
  { name: "logo", type: "file", help: "JPEG, PNG or WebP, up to 5 MB. Leave empty to keep the current logo." },
  { name: "primary_color", help: "Like #0f766e" },
  { name: "secondary_color", help: "Like #f2a900" },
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
  { name: "google_staff_login", type: "checkbox", label: "Staff may sign in with Google" },
  { name: "annual_leave_days", type: "number", label: "Annual leave per year (days)", help: "Working days. 0 means no limit." },
  { name: "sick_leave_days", type: "number", label: "Sick leave per year (days)", help: "0 means no limit." },
  { name: "leave_rest_days", label: "Weekly rest days", help: "Not counted as leave. Like sat,sun, or none." },
  { name: "tax_registration_number", help: "Printed on invoices." },
  { name: "invoice_prefix", help: "Invoice numbers look like INV-000001." },
  { name: "notify_sms", type: "checkbox", label: "Offer notifications by SMS (Brevo charges per message)" },
  { name: "notify_whatsapp", type: "checkbox", label: "Offer notifications by WhatsApp (needs SMS too)" },
];

export function Settings() {
  const { data, error, reload } = useData<Row>("hotel/settings/");
  const [saved, setSaved] = useState("");
  const save = (section: string) => async (values: Row) => {
    setSaved("");
    await api("hotel/settings/", { method: "PATCH", body: values });
    setSaved(section);
    reload();
  };

  return (
    <div className="space-y-8">
      <PageHeader title="Hotel settings" />
      {!data ? (error ? <ErrorNote message={error} /> : <Spinner />) : (
        <div className="grid gap-6 lg:grid-cols-2">
          <section className="card">
            <h2 className="mb-3 font-semibold">Branding and contact</h2>
            {data.logo && <img src={data.logo} alt="Current logo" className="mb-3 size-16 rounded object-cover" />}
            {saved === "profile" && <Notice>Saved.</Notice>}
            <Form submit="Save branding" initial={data} fields={PROFILE} onSubmit={save("profile")} />
          </section>
          <section className="card">
            <h2 className="mb-3 font-semibold">Operations</h2>
            {saved === "options" && <Notice>Saved.</Notice>}
            <Form submit="Save options" initial={data} fields={OPTIONS} onSubmit={save("options")} />
          </section>
        </div>
      )}
      <Policies />
    </div>
  );
}
