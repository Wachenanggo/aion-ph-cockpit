/* AION PH Cockpit service worker.
 * Caches only the public app shell (HTML, CSS, JS, icons, manifest).
 * /api/* is never cached or intercepted: vehicle data and anything tied to a
 * signed-in session always comes from the network.
 */
const VERSION = "aion-ph-v1.4.5";
const SHELL = [
  "/",
  "/offline.html",
  "/static/styles.css",
  "/static/app.js",
  "/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname === "/healthz" || url.pathname === "/readyz") return;

  if (req.mode === "navigate") {
    // Network first so updates arrive; fall back to the cached shell, then the offline page.
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && url.pathname === "/") {
            const copy = res.clone();
            caches.open(VERSION).then((c) => c.put("/", copy));
          }
          return res;
        })
        .catch(() => caches.match("/").then((r) => r || caches.match("/offline.html")))
    );
    return;
  }

  if (SHELL.includes(url.pathname)) {
    // Network first, so the page and its script always come from the same release.
    // The cache is only a fallback for offline use. Asset URLs carry ?v=<release>.
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(VERSION).then((c) => c.put(url.pathname, copy));
          }
          return res;
        })
        .catch(() => caches.match(url.pathname, { ignoreSearch: true }))
    );
  }
});
