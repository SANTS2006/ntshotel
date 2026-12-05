/** Staff screen: the words and photos on the hotel's public website. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { ExternalLink } from "lucide-react";
import { api, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ResourcePage } from "../components/ResourcePage";
import { ErrorNote, Form, Notice, PageHeader, Section, Skeleton, Tabs, buttonClass, useData, type Field } from "../components/ui";

const area = (name: string, label: string, help?: string): Field => ({ name, label, type: "textarea", help });

const ABOUT: Field[] = [
  area("history", "Hotel history"), area("mission", "Mission"), area("vision", "Vision"), area("management", "Management"),
  area("highlights", "Highlights", "One per line."), area("facilities", "Facilities", "One per line."),
  area("dining", "Restaurant and dining", "Shown when the restaurant is switched on."), area("directions", "Directions"),
  area("faqs", "Questions and answers", "Question on one line, the answer under it, then a blank line."),
];

const POLICY: Field[] = [
  area("terms", "Terms and Conditions", "Guests accept these when they register."),
  area("privacy_policy", "Privacy Policy", "Guests accept this when they register."),
  area("booking_policy", "Booking Policy"), area("checkin_policy", "Check-in and Check-out Policy"),
  area("guest_rules", "Guest Rules and Regulations"),
];

const PHOTOS = {
  slug: "website-photos", title: "Gallery photos", group: "Marketing", endpoint: "website-photos/", perms: ["website.manage"],
  columns: [{ key: "image", title: "Photo", render: (r: Row) => <img src={r.image} alt={r.caption || "Gallery photo"} className="size-16 rounded object-cover" /> }, { key: "caption" }, { key: "sort_order", title: "Order" }],
  create: { perms: ["website.manage"], fields: [{ name: "image", type: "file" as const, required: true }, { name: "caption" }, { name: "sort_order", type: "number" as const }] },
  actions: [{ label: "Remove", path: "", method: "DELETE" as const, danger: true, perms: ["website.manage"] }],
};

export function Website() {
  const { me, can } = useAuth();
  const { data, error, reload } = useData<Row>("hotel/website/");
  const [saved, setSaved] = useState("");
  const [tab, setTab] = useState("about");
  const save = (section: string) => async (values: Row) => {
    setSaved("");
    await api("hotel/website/", { method: "PATCH", body: values });
    setSaved(section);
    reload();
  };
  const tabs = [{ value: "about", label: "About the hotel" }, { value: "policies", label: "Policies" },
    ...(can("website.manage") ? [{ value: "photos", label: "Gallery photos" }] : [])];

  return (
    <>
      <PageHeader title="Website" description="The words and photos guests see. Colours, logo and contact details are under Settings.">
        <Link className={buttonClass("secondary")} to={`/hotels/${me!.tenant}`}><ExternalLink className="size-4" aria-hidden="true" /> View the website</Link>
      </PageHeader>
      <Tabs label="Website" tabs={tabs} value={tab} onChange={(t) => (setTab(t), setSaved(""))} />
      <div className="mt-6">
        {tab === "photos" ? <ResourcePage embedded resource={PHOTOS} />
          : !data ? (error ? <ErrorNote message={error} /> : <Skeleton />)
          : tab === "about" ? (
            <Section title="About the hotel" description="Leave a box empty to hide that part of your website.">
              {saved === "about" && <Notice>Saved.</Notice>}
              <Form submit="Save pages" initial={data} fields={ABOUT} onSubmit={save("about")} />
            </Section>
          ) : (
            <Section title="Policies" description="Write your own. The cancellation policy page comes from the terms set under Settings.">
              {saved === "policies" && <Notice>Saved.</Notice>}
              <Form submit="Save policies" initial={data} fields={POLICY} onSubmit={save("policies")} />
            </Section>
          )}
      </div>
    </>
  );
}
