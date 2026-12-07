/** What visitors can send from a public website: a contact message, feedback, and a WhatsApp chat link. */
import { MessageCircle } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { post } from "../lib/api";
import { Form, Modal, Notice, buttonClass, label } from "./ui";

/** `base` is "public/platform" or "public/hotels/<slug>". */
export function ContactForm({ base, who, privacy }: { base: string; who: string; privacy: string }) {
  const [sent, setSent] = useState("");
  if (sent) return <Notice>{sent}</Notice>;
  return (
    <>
      <p className="mb-3 text-sm text-slate-500">
        We only use your details to reply to you. Read our <Link className="link" target="_blank" to={privacy}>Privacy Policy</Link>.
      </p>
      <Form submit="Send message" fields={[
        { name: "name", label: "Full name", required: true },
        { name: "email", type: "email", required: true },
        { name: "phone", label: "Phone number" },
        { name: "message", type: "textarea", required: true },
        { name: "consent", type: "checkbox", label: `I agree that ${who} may use these details to reply to me.` },
      ]} onSubmit={async (v) => setSent((await post(`${base}/contact/`, { ...v, consent: !!v.consent }, false)).detail)} />
    </>
  );
}

const RATINGS = [5, 4, 3, 2, 1].map((n) => ({ value: String(n), label: `${n} out of 5${n === 5 ? ": excellent" : n === 1 ? ": poor" : ""}` }));
const TOPICS = ["service", "rooms", "website", "staff", "other"];

/** A link-style button that opens the feedback form. */
export function FeedbackButton({ base, who, className = "rounded px-1 transition-colors hover:bg-white/10 hover:text-white" }: { base: string; who: string; className?: string }) {
  const [open, setOpen] = useState(false);
  const [sent, setSent] = useState("");
  const close = () => (setOpen(false), setSent(""));
  return (
    <>
      <button type="button" className={className} onClick={() => setOpen(true)}>Give feedback</button>
      <Modal title="Give feedback" open={open} onClose={close}>
        {sent ? <Notice>{sent}</Notice> : (
          <>
            <p className="mb-3 text-sm text-slate-500">Tell us how we are doing. Your feedback goes to {who}. Your name and email are optional.</p>
            <Form submit="Send feedback" fields={[
              { name: "rating", type: "select", options: RATINGS, required: true, label: "Your rating" },
              { name: "category", type: "select", label: "About", options: TOPICS.map((value) => ({ value, label: label(value) })) },
              { name: "message", type: "textarea", label: "Your feedback" },
              { name: "name", label: "Your name" },
              { name: "email", type: "email", label: "Your email" },
            ]} onSubmit={async (v) => setSent((await post(`${base}/feedback/`, { ...v, rating: Number(v.rating), category: v.category || "other" }, false)).detail)} />
          </>
        )}
      </Modal>
    </>
  );
}

export function WhatsAppLink({ number, text }: { number?: string; text: string }) {
  const digits = (number ?? "").replace(/\D/g, "");
  if (!digits) return null;
  return (
    <a className={buttonClass("secondary")} target="_blank" rel="noreferrer" href={`https://wa.me/${digits}?text=${encodeURIComponent(text)}`}>
      <MessageCircle className="size-4 text-emerald-600" aria-hidden="true" /> Chat on WhatsApp
    </a>
  );
}
