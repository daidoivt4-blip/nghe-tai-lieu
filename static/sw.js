// Service worker: lưu giao diện để mở tức thì (kể cả khi mất mạng hoặc máy chủ đang thức dậy). Không lưu dữ liệu API.
const CACHE = 'nghe-tai-lieu-v10';
const SHELL = ['./', 'index.html', 'style.css', 'app.js', 'manifest.webmanifest',
  'icons/icon-192.png', 'icons/icon-512.png', 'icons/apple-touch-icon.png'];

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
  // Ưu tiên bản mới từ mạng; nếu mạng yếu hoặc máy chủ đang thức dậy (>3.5s) thì mở ngay bản lưu trên máy và cập nhật ngầm
  e.respondWith((async () => {
    const net = fetch(e.request).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
      return res;
    });
    const cached = await caches.match(e.request);
    if (!cached) {
      try { return await net; } catch (_) { return (await caches.match('index.html')) || Response.error(); }
    }
    const timer = new Promise((r) => setTimeout(() => r(null), 3500));
    try {
      const fast = await Promise.race([net, timer]);
      return fast || cached;
    } catch (_) {
      return cached;
    }
  })());
});
