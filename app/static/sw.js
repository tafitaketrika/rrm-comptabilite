/* RRM Comptabilité – Service Worker v9 (tolère cold start Render) */
const CACHE_VERSION = 'rrm-v10-20261227';
const STATIC_CACHE = CACHE_VERSION + '-static';
const PAGE_CACHE = CACHE_VERSION + '-pages';

/** Délai réseau avant secours offline (Render Free peut prendre 30–50 s au réveil) */
const NETWORK_TIMEOUT_MS = 55000;

const PRECACHE_URLS = [
  '/static/manifest.json',
  '/static/favicon.ico',
  '/static/favicon-32.png',
  '/static/favicon-180.png',
  '/static/favicon.png',
  '/static/logo_le_fourmi.jpg',
  '/static/offline.html',
  '/static/js/offline-sync.js',
  'https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css',
  'https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.1/font/bootstrap-icons.css',
  'https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE)
      .then((cache) => Promise.allSettled(
        PRECACHE_URLS.map((url) => cache.add(url).catch(() => null))
      ))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => !k.startsWith(CACHE_VERSION)).map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

async function offlinePage() {
  const cached = await caches.match('/static/offline.html', { ignoreSearch: true });
  if (cached) return cached;
  return new Response(
    '<!DOCTYPE html><html lang="fr"><meta charset="utf-8"><title>Hors ligne</title>' +
    '<body style="font-family:system-ui;text-align:center;padding:3rem">' +
    '<h1>Connexion difficile</h1><p>Le serveur peut être en train de démarrer. Réessayez dans 30 secondes.</p>' +
    '<p><a href="/">Réessayer</a></p></body></html>',
    { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
  );
}

function offlineJson() {
  return new Response(
    JSON.stringify({ error: 'offline', message: 'Serveur indisponible temporairement' }),
    { status: 503, headers: { 'Content-Type': 'application/json' } }
  );
}

/** fetch avec délai long (cold start Render) */
function fetchWithTimeout(req, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  return fetch(req, { signal: ctrl.signal }).finally(() => clearTimeout(timer));
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);

  if (url.origin !== self.location.origin && !url.hostname.includes('jsdelivr.net')) {
    return;
  }

  // Auth / logout : toujours réseau, jamais page offline trompeuse
  if (url.pathname === '/logout' || url.pathname.startsWith('/login') || url.pathname.startsWith('/auth')) {
    event.respondWith(
      fetchWithTimeout(req, NETWORK_TIMEOUT_MS).catch(() => offlinePage())
    );
    return;
  }

  // POST / PUT / DELETE : réseau uniquement
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    event.respondWith(
      fetchWithTimeout(req, NETWORK_TIMEOUT_MS).catch(() => offlineJson())
    );
    return;
  }

  // API cartes / listes : réseau uniquement, jamais cache HTML
  if (url.pathname.indexOf('/projects/cards') !== -1 || url.pathname.indexOf('/projects/lists') !== -1) {
    event.respondWith(
      fetchWithTimeout(req, NETWORK_TIMEOUT_MS).catch(() => offlineJson())
    );
    return;
  }

  // Fichiers statiques + CDN
  if (url.pathname.startsWith('/static/') || url.hostname.includes('jsdelivr.net')) {
    event.respondWith((async () => {
      const cached = await caches.match(req, { ignoreSearch: true });
      try {
        const res = await fetch(req);
        if (res && res.ok) {
          const cache = await caches.open(STATIC_CACHE);
          try { cache.put(req, res.clone()); } catch (e) { /* ignore */ }
        }
        return res;
      } catch (e) {
        if (cached) return cached;
        return offlinePage();
      }
    })());
    return;
  }

  // Pages HTML : network-first avec délai long
  if (req.mode === 'navigate' || (req.headers.get('accept') || '').includes('text/html')) {
    event.respondWith((async () => {
      try {
        const res = await fetchWithTimeout(req, NETWORK_TIMEOUT_MS);
        if (res && res.ok) {
          const cache = await caches.open(PAGE_CACHE);
          try { cache.put(req, res.clone()); } catch (e) { /* ignore */ }
        }
        return res;
      } catch (e) {
        let hit = await caches.match(req, { ignoreSearch: true });
        if (hit) return hit;
        hit = await caches.match(url.pathname);
        if (hit) return hit;
        if (url.pathname.startsWith('/budgets')) {
          hit = await caches.match('/budgets/new') || await caches.match('/budgets/');
          if (hit) return hit;
        }
        if (url.pathname.startsWith('/journal')) {
          hit = await caches.match('/journal/new') || await caches.match('/journal/');
          if (hit) return hit;
        }
        return offlinePage();
      }
    })());
  }
});

self.addEventListener('message', (event) => {
  if (event.data === 'SKIP_WAITING') self.skipWaiting();
});
