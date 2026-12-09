/** A phone number in two steps: choose the country code, then type the number that follows it.
 *  The value kept is the whole number with its code, like +23276123456. */
import { useState } from "react";
import { COUNTRIES, joinPhone, splitPhone } from "../lib/countries";

export function PhoneInput({ value, onChange, required, label }: { value?: string; onChange: (v: string) => void; required?: boolean; label: string }) {
  const start = splitPhone(value);
  const [iso, setIso] = useState(start.iso);
  const [national, setNational] = useState(start.national);
  const dial = COUNTRIES.find((c) => c.iso === iso)?.dial ?? "";
  return (
    <div className="flex gap-2">
      <select aria-label={`Country code for the ${label}`} className="input !w-32 shrink-0 !px-2.5 !pr-8" value={iso}
        onChange={(e) => { setIso(e.target.value); onChange(joinPhone(e.target.value, national)); }}>
        {COUNTRIES.map((c) => <option key={c.iso} value={c.iso}>{c.iso} +{c.dial} {c.name}</option>)}
      </select>
      <div className="relative min-w-0 flex-1">
        <span aria-hidden="true" className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-sm text-slate-500">+{dial}</span>
        <input className="input" style={{ paddingLeft: `${1.1 + dial.length * 0.55}rem` }} type="tel" inputMode="tel" autoComplete="tel-national" required={required}
          aria-label={`The ${label}, after the country code`} placeholder="Enter your number" value={national}
          onChange={(e) => { const clean = e.target.value.replace(/[^\d\s-]/g, ""); setNational(clean); onChange(joinPhone(iso, clean)); }} />
      </div>
    </div>
  );
}
