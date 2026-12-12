/* STECH MART service worker: lets the app install and open fast. It only caches the app's own files
   (never the API, never payments), and always tries the network first so updates show up straight away. */
const CACHE = "stech-mart-v17";
const SHELL = ["/", "/index.html", "/offline.html", "/manifest.webmanifest", "/images/pwa-192.png"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;   // API, Paystack, Cloudinary: untouched
  event.respondWith(
    fetch(request).then(response => {
      if (response.ok) { const copy = response.clone(); caches.open(CACHE).then(cache => cache.put(request, copy)); }
      return response;
    }).catch(() => caches.match(request).then(hit => hit || (request.mode === "navigate" ? caches.match("/offline.html") : Response.error())))
  );
});
