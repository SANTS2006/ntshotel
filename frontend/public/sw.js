// NTS Hospitality Hub service worker: makes the site installable and keeps it usable on a bad connection.
// It stores only public, unchanging files. Pages, the API, uploaded pictures and WebSockets always go to the network,
// so nothing private (bookings, accounts, messages) is ever kept on the device by this file.
const STATIC = "ntshotel-static-v2";
const SHELL = ["/offline.html", "/logo-96.png", "/icon-192.png", "/theme.js"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(STATIC).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("ntshotel-") && k !== STATIC).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

const NEVER = /^\/(api|ws|media|django-admin)\/|^\/(sw\.js|robots\.txt)$|^\/sitemap/;
const FILES = /\.(?:js|css|png|jpe?g|webp|svg|ico|woff2|webmanifest)$/;

async function keep(request, response) {
  const noStore = (response.headers.get("Cache-Control") || "").includes("no-store");
  if (response.ok && response.type === "basic" && !noStore) (await caches.open(STATIC)).put(request, response.clone());
  return response;
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || NEVER.test(url.pathname)) return;

  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => caches.match("/offline.html")));
    return;
  }
  if (url.pathname.startsWith("/assets/")) {
    // file names carry a hash of their contents: a stored copy is never out of date
    event.respondWith(caches.match(request).then((hit) => hit || fetch(request).then((r) => keep(request, r))));
    return;
  }
  if (FILES.test(url.pathname)) {
    event.respondWith(
      caches.match(request).then((hit) => {
        const fresh = fetch(request).then((r) => keep(request, r)).catch(() => hit);
        return hit || fresh;
      }),
    );
  }
});
