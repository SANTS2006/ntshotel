/** A phone number in two steps: choose the country code, then type the number that follows it.
 *  The value kept is the whole number with its code, like +23276123456. */
import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Search } from "lucide-react";
import { COUNTRIES, joinPhone, splitPhone } from "../lib/countries";

export function PhoneInput({ value, onChange, required, label }: { value?: string; onChange: (v: string) => void; required?: boolean; label: string }) {
  const start = splitPhone(value);
  const [iso, setIso] = useState(start.iso);
  const [national, setNational] = useState(start.national);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const country = COUNTRIES.find((c) => c.iso === iso) ?? COUNTRIES[0];

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", key); };
  }, [open]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase().replace(/^\+/, "");
    return q ? COUNTRIES.filter((c) => c.name.toLowerCase().includes(q) || c.iso.toLowerCase() === q || c.dial.startsWith(q)) : COUNTRIES;
  }, [query]);

  const pick = (c: typeof country) => { setIso(c.iso); setOpen(false); setQuery(""); onChange(joinPhone(c.iso, national)); };

  return (
    <div className="flex gap-2" ref={box}>
      <div className="relative shrink-0">
        <button type="button" aria-haspopup="listbox" aria-expanded={open} aria-label={`Country code for the ${label}: ${country.name} +${country.dial}`}
          onClick={() => setOpen((o) => !o)} className="input flex !w-auto items-center gap-2 !px-3 text-left">
          <span className="rounded bg-white/10 px-1.5 py-0.5 text-[11px] font-semibold tracking-wide">{country.iso}</span>
          <span className="text-sm">+{country.dial}</span>
          <ChevronDown size={14} className={`text-slate-400 transition-transform ${open ? "rotate-180" : ""}`} />
        </button>
        {open && (
          <div className="absolute left-0 top-full z-50 mt-2 w-72 max-w-[85vw] overflow-hidden rounded-xl border border-white/10 bg-[#0f1a2b] shadow-2xl shadow-black/40">
            <div className="relative border-b border-white/10 p-2">
              <Search size={14} className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-slate-400" />
              <input autoFocus aria-label="Search countries" className="input !py-2 !pl-8 text-sm" placeholder="Search country or code" value={query} onChange={(e) => setQuery(e.target.value)} />
            </div>
            <ul role="listbox" aria-label="Country codes" className="max-h-60 overflow-y-auto p-1">
              {shown.map((c) => (
                <li key={c.iso} role="option" aria-selected={c.iso === iso}>
                  <button type="button" onClick={() => pick(c)}
                    className={`flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-white/10 ${c.iso === iso ? "bg-white/10" : ""}`}>
                    <span className="w-7 shrink-0 rounded bg-white/10 py-0.5 text-center text-[11px] font-semibold">{c.iso}</span>
                    <span className="min-w-0 flex-1 truncate">{c.name}</span>
                    <span className="text-slate-400">+{c.dial}</span>
                  </button>
                </li>
              ))}
              {!shown.length && <li className="px-3 py-4 text-center text-sm text-slate-400">No country found</li>}
            </ul>
          </div>
        )}
      </div>
      <div className="relative min-w-0 flex-1">
        <span aria-hidden="true" className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-sm text-slate-400">+{country.dial}</span>
        <input className="input" style={{ paddingLeft: `${1.9 + country.dial.length * 0.62}rem` }} type="tel" inputMode="tel" autoComplete="tel-national" required={required}
          aria-label={`The ${label}, after the country code`} placeholder="Enter your number" value={national}
          onChange={(e) => { const clean = e.target.value.replace(/[^\d\s-]/g, ""); setNational(clean); onChange(joinPhone(iso, clean)); }} />
      </div>
    </div>
  );
}
