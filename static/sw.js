// Service worker: mở ứng dụng tức thì (~0,02s) cho cả 2 đường dẫn độc lập (/) và (/congcu); CHẶN HẲN màn hình chờ "WELCOME TO RENDER / APPLICATION LOADING".
const CACHE = 'nghe-tai-lieu-v16';
const SHELL = ['/', '/congcu', '/index.html', '/style.css', '/app.js', '/manifest.webmanifest',
  '/icons/icon-192.png', '/icons/icon-512.png', '/icons/apple-touch-icon.png'];

const isRealAppResponse = (res) => !!(res && res.ok && res.headers.get('X-App') === 'nghe-tai-lieu');

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/')) return;
  const p = url.pathname.replace(/\/+$/, '') || '/';
  const isNav = e.request.mode === 'navigate' || p === '/' || p === '/congcu' || p === '/cong-cu' || url.pathname.endsWith('/index.html');

  e.respondWith((async () => {
    const cached = (await caches.match(e.request)) || (isNav ? ((await caches.match('/index.html')) || (await caches.match('/'))) : null);

    const net = fetch(e.request, { cache: 'no-store' }).then((res) => {
      if (isRealAppResponse(res)) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
        return res;
      }
      fetch('/api/health?wake=' + Date.now(), { cache: 'no-store' }).catch(() => {});
      return cached || res;
    });

    if (!cached) {
      try { return await net; } catch (_) { return (await caches.match('/index.html')) || Response.error(); }
    }
    const timer = new Promise((r) => setTimeout(() => r(null), 1800));
    try {
      const fast = await Promise.race([net, timer]);
      return fast || cached;
    } catch (_) {
      return cached;
    }
  })());
});
