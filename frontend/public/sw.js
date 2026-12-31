// WhatsFlow AI Service Worker — Lightweight App-Shell & Static Asset Cache
const CACHE_NAME = 'whatsflow-shell-v1';
const SHELL_URLS = [
  '/',
  '/downloads',
  '/manifest.json?v=1',
  '/icon-192.png?v=1',
  '/icon-512.png?v=1',
  '/apple-touch-icon.png?v=1',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_URLS).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) =>
        Promise.all(
          keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  let url;
  try {
    url = new URL(req.url);
  } catch {
    return;
  }

  // Never intercept cross-origin API calls, SSE streams, or downloadable binaries
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/webhook/') || url.pathname.startsWith('/embed/')) return;
  if (url.pathname.startsWith('/downloads/')) return;

  // Navigation requests: network-first with cached shell fallback when offline
  if (req.mode === 'navigate' || (req.headers.get('accept') || '').includes('text/html')) {
    event.respondWith(
      fetch(req).catch(() => caches.match(url.pathname).then((hit) => hit || caches.match('/')))
    );
    return;
  }

  // Static Next.js assets & icons: cache-first with background refresh
  if (url.pathname.startsWith('/_next/static/') || url.pathname.endsWith('.png') || url.pathname.endsWith('.ico') || url.pathname.endsWith('.svg')) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const net = fetch(req)
          .then((res) => {
            if (res && res.ok) {
              const copy = res.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(req, copy)).catch(() => {});
            }
            return res;
          })
          .catch(() => cached || new Response('', { status: 504, statusText: 'Offline' }));
        return cached || net;
      })
    );
  }
});
