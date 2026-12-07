/** Whose name, logo and colours the screen wears. Inside a hotel that is the hotel's own and never the platform's;
 *  only the platform's own screens show the NTS Hospitality Hub mark. */
import { useEffect, useSyncExternalStore } from "react";
import type { Row } from "../lib/api";
import { useData } from "./ui";

export type Brand = { name: string; logo?: string | null; color?: string; secondary?: string; slug?: string };

const HEX = /^#[0-9a-f]{6}$/i;
let current: Brand | null = null;
const listeners = new Set<() => void>();

const channels = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const toHex = (c: number[]) => `#${c.map((n) => Math.round(n).toString(16).padStart(2, "0")).join("")}`;
const mix = (h: string, to: number[], t: number) => toHex(channels(h).map((n, i) => n + (to[i] - n) * t));
const light = (h: string) => {
  const [r, g, b] = channels(h).map((n) => { const s = n / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
/** Very light colours are darkened until white text on them can be read. */
const readable = (h: string) => { let c = h; for (let i = 0; i < 8 && light(c) > 0.3; i++) c = mix(c, [0, 0, 0], 0.18); return c; };

function paint(b: Brand | null) {
  const style = document.documentElement.style;
  const keys = ["--brand", "--brand-2", "--navy"];
  if (!b || !HEX.test(b.color ?? "")) return keys.forEach((k) => style.removeProperty(k));
  const main = readable(b.color!);
  style.setProperty("--brand", main);
  style.setProperty("--navy", mix(main, [8, 12, 22], 0.72));
  if (HEX.test(b.secondary ?? "")) style.setProperty("--brand-2", b.secondary!);
  else style.removeProperty("--brand-2");
}

/** What installing the app, or pinning it to a home screen, shows: the hotel's name, icon and colour. */
const defaults = new WeakMap<Element, Record<string, string>>();
function installDetails(b: Brand | null) {
  const set = (el: Element | null, attr: string, value: string | undefined) => {
    if (!el) return;
    const saved = defaults.get(el) ?? {};
    if (!(attr in saved)) saved[attr] = el.getAttribute(attr) ?? "";
    defaults.set(el, saved);
    el.setAttribute(attr, value ?? saved[attr]);
  };
  const hotel = b?.slug ? `/api/v1/public/hotels/${b.slug}` : "";
  set(document.querySelector('link[rel="manifest"]'), "href", hotel ? `${hotel}/manifest/` : undefined);
  set(document.querySelector('link[rel="apple-touch-icon"]'), "href", hotel ? `${hotel}/icon.png?size=180` : undefined);
  // the browser tab and taskbar show the hotel's own icon while you are in its space
  document.querySelectorAll('link[rel="icon"]').forEach((l) => {
    set(l, "href", hotel ? `${hotel}/icon.png?size=64` : undefined);
    set(l, "type", hotel ? "image/png" : undefined);
    set(l, "sizes", hotel ? "64x64" : undefined);
  });
  set(document.querySelector('meta[name="apple-mobile-web-app-title"]'), "content", b?.slug ? b.name : undefined);
  set(document.querySelector('meta[name="application-name"]'), "content", b?.slug ? b.name : undefined);
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => set(m, "content", b?.slug && HEX.test(b.color ?? "") ? b.color : undefined));
}

/** null means the platform's own look. */
export function setBrand(next: Brand | null) {
  current = next;
  paint(next);
  installDetails(next);
  listeners.forEach((l) => l());
}

export const useBrand = () => useSyncExternalStore((cb) => (listeners.add(cb), () => void listeners.delete(cb)), () => current);

/** The hotel a screen belongs to, fetched from its public profile. Pass null for the platform. */
export function useHotelBrand(slug?: string | null) {
  const own = slug && slug !== "platform" ? slug : null;
  const { data } = useData<Row>(own ? `public/hotels/${encodeURIComponent(own)}/` : null);
  useEffect(() => {
    if (!own) return setBrand(null);
    // until the profile arrives the hotel's web code stands in, so nothing of the platform shows meanwhile
    setBrand(data
      ? { slug: own, name: data.name, logo: data.logo, color: data.primary_color, secondary: data.secondary_color }
      : { slug: own, name: own.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) });
    return () => setBrand(null);
  }, [own, data]);
  return data;
}

export const initialsOf = (name: string) => {
  const words = name.replace(/[-_]+/g, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w[0] ?? ""));
  return (words.slice(0, 2).map((w) => w[0]).join("") || name.slice(0, 1) || "H").toUpperCase();
};

/** The hotel's logo, or its first letters on its colour; the NTS Hospitality Hub mark only outside any hotel. */
export function BrandLogo({ className = "size-8" }: { className?: string }) {
  const brand = useBrand();
  if (!brand) return <img src="/logo-96.png" alt="" width={96} height={96} className={`${className} object-contain`} />;
  if (brand.logo) return <img src={brand.logo} alt="" className={`${className} rounded-[22%] object-cover`} />;
  return (
    <svg aria-hidden="true" viewBox="0 0 40 40" className={className}>
      <rect width="40" height="40" rx="9" fill="var(--brand, #0f766e)" />
      <text x="20" y="20" textAnchor="middle" dominantBaseline="central" fontSize={initialsOf(brand.name).length > 1 ? 17 : 22}
        fontWeight="600" fontFamily="inherit" fill="#fff">{initialsOf(brand.name)}</text>
    </svg>
  );
}
