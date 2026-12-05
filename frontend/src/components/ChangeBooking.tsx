import { useState } from "react";
import { post, type Row } from "../lib/api";
import { Button, ErrorNote, Form } from "./ui";

/** New dates or guest numbers: see the new price first, then confirm it. Staff and guests use the same steps. */
export function ChangeBooking({ booking, onDone, guest = false }: { booking: Row; onDone: () => void; guest?: boolean }) {
  const [asked, setAsked] = useState<{ body: Row; quote: Row } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const start = asked?.body ?? { check_in: booking.check_in, check_out: booking.check_out, adults: booking.adults, children: booking.children };
  const path = guest ? `my/bookings/${booking.id}` : `reservations/${booking.id}`;

  if (!asked)
    return (
      <Form submit="See the new price" initial={start} fields={[
        { name: "check_in", type: "date", required: true },
        { name: "check_out", type: "date", required: true },
        { name: "adults", type: "number", required: true },
        { name: "children", type: "number", required: true },
      ]} onSubmit={async (v) => {
        const body = { ...v, adults: Number(v.adults), children: Number(v.children) };
        setError("");
        setAsked({ body, quote: await post(`${path}/change-quote/`, body) });
      }} />
    );

  const q = asked.quote;
  const confirm = () => {
    setBusy(true);
    setError("");
    post(`${path}/change/`, { ...asked.body, expected_total: q.new_total })
      .then(onDone)
      .catch((e) => (setError(e.message), setBusy(false)));
  };
  return (
    <div className="space-y-2 rounded-xl border border-line bg-canvas p-4 text-sm">
      <p>{asked.body.check_in} to {asked.body.check_out}, {asked.body.adults} adult(s), {asked.body.children} child(ren)</p>
      <p>New total <b>{q.currency} {q.new_total}</b> (was {q.old_total}). Paid {q.paid}.</p>
      {Number(q.balance) > 0 && <p>{guest ? "Still to pay" : "Balance to collect"}: {q.currency} {q.balance}</p>}
      {Number(q.to_refund) > 0 && <p>{guest ? "The hotel will refund you" : "To give back to the guest"}: {q.currency} {q.to_refund}</p>}
      {q.note && <p className="text-rose-700">{q.note}</p>}
      <p className="text-slate-500">Nights already booked keep their price.{guest ? "" : " A guest with a confirmed booking is emailed."}</p>
      <ErrorNote message={error} />
      <div className="flex gap-2">
        <Button busy={busy} onClick={confirm}>Make the change</Button>
        <Button variant="secondary" onClick={() => setAsked(null)}>Edit</Button>
      </div>
    </div>
  );
}
