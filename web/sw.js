const SHELL = 'jamsync-shell-v4.1';
const STATIC = [
  '/assets/player.css?v=4',
  '/assets/player.js?v=4',
  '/assets/sync.js?v=4',
  '/assets/storage_cache.js?v=4',
  '/assets/library.js?v=4',
  '/assets/rotation.webp',
];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(SHELL).then(async cache => {
    const core = ['/', ...STATIC.filter(u => !u.includes('rotation.webp'))];
    await cache.addAll(core);
    try { await cache.add('/assets/rotation.webp'); } catch { /* optional art */ }
  }).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys
    .filter(key => key.startsWith('jamsync-shell-') && key !== SHELL)
    .map(key => caches.delete(key)))).then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (event.request.mode === 'navigate' && url.pathname === '/') {
    event.respondWith(fetch(event.request).catch(() => caches.open(SHELL).then(cache => cache.match('/'))));
    return;
  }
  if (!(STATIC.includes(url.pathname + url.search) || STATIC.includes(url.pathname))) return;
  event.respondWith((async () => {
    const cache = await caches.open(SHELL);
    const cached = await cache.match(event.request);
    try {
      const res = await fetch(event.request);
      if (res.ok) await cache.put(event.request, res.clone());
      return res;
    } catch {
      if (cached) return cached;
      throw new Error('offline');
    }
  })());
});
