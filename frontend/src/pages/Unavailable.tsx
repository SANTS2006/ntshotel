/** What a visitor sees when a hotel is paused or removed. Nothing private is shown: no reason, no money, no staff. */
import { Cross, Trash2 } from "lucide-react";

export function Unavailable({ kind, name, email, phone }: { kind: "suspended" | "deleted"; name?: string; email?: string; phone?: string }) {
  const gone = kind === "deleted";
  const Icon = gone ? Trash2 : Cross;
  return (
    <main className={`grid min-h-screen place-items-center px-6 py-16 ${gone ? "bg-stone-100 text-stone-800" : "bg-sky-50 text-slate-800"}`}>
      <section className="w-full max-w-lg text-center">
        <div className={`mx-auto grid size-24 place-items-center rounded-full ${gone ? "bg-stone-300 text-stone-600" : "bg-sky-100 text-sky-600"}`}>
          <Icon className="size-11" aria-hidden="true" />
        </div>
        {!gone && name && <p className="mt-6 text-sm font-medium uppercase tracking-[0.18em] text-slate-500">{name}</p>}
        <h1 className="mt-4 text-3xl font-semibold leading-tight md:text-4xl">
          {gone ? "This Website Is No Longer Available" : "This Hotel Is Temporarily Unavailable"}
        </h1>
        <p className="mt-4 text-base leading-relaxed text-slate-600">
          {gone
            ? "The website or service you are trying to access is no longer available. Please contact the business directly if you need further assistance."
            : "We're sorry, but this hotel's online system is currently unavailable. Please contact the business administrator for further information."}
        </p>
        {!gone && (email || phone) && (
          <p className="mt-6 text-sm text-slate-600">
            {email && <a className="link" href={`mailto:${email}`}>{email}</a>}{email && phone && " · "}{phone && <a className="link" href={`tel:${phone}`}>{phone}</a>}
          </p>
        )}
      </section>
    </main>
  );
}
