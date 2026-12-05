/** Title, description, social cards, canonical address and structured data for the current page.
 *  Set in the browser: search engines that run scripts see it; link previews that do not run scripts will not. */

export type PageInfo = {
  title: string;
  description?: string;
  image?: string | null;
  jsonLd?: Record<string, unknown>;
};

function tag(selector: string, make: () => HTMLElement) {
  return document.head.querySelector<HTMLElement>(selector) ?? document.head.appendChild(make());
}

function meta(key: "name" | "property", name: string, content: string) {
  const el = tag(`meta[${key}="${name}"]`, () => {
    const m = document.createElement("meta");
    m.setAttribute(key, name);
    return m;
  });
  el.setAttribute("content", content);
}

export function setPage({ title, description = "", image, jsonLd }: PageInfo) {
  const url = window.location.origin + window.location.pathname;
  const picture = image ? new URL(image, window.location.origin).href : "";
  const text = description.replace(/\s+/g, " ").trim().slice(0, 160);
  document.title = title;
  meta("name", "description", text);
  meta("property", "og:title", title);
  meta("property", "og:description", text);
  meta("property", "og:type", "website");
  meta("property", "og:url", url);
  meta("property", "og:image", picture);
  meta("name", "twitter:card", picture ? "summary_large_image" : "summary");
  meta("name", "twitter:title", title);
  meta("name", "twitter:description", text);
  meta("name", "twitter:image", picture);
  tag('link[rel="canonical"]', () => Object.assign(document.createElement("link"), { rel: "canonical" })).setAttribute("href", url);
  const script = tag('script[type="application/ld+json"]', () =>
    Object.assign(document.createElement("script"), { type: "application/ld+json" }));
  script.textContent = jsonLd ? JSON.stringify({ "@context": "https://schema.org", ...jsonLd }) : "";
}

const PRIVATE = /^\/(app|account|login|activate|forgot-password|reset-password|q\/)|\/(my-bookings|payment|dashboard)(\/|$)/;

/** Ask search engines to leave signed-in and personal pages alone. */
export function markPrivate(pathname: string) {
  meta("name", "robots", PRIVATE.test(pathname) ? "noindex, nofollow" : "index, follow");
}
