// Retirement kill-switch. Replaces the application service worker for returning
// visitors: it removes every cache, unregisters itself and reloads open pages so
// they hit the site-wide redirect. It handles no fetches.
self.addEventListener('install', () => self.skipWaiting());

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) await caches.delete(key);
    await self.registration.unregister();
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of windows) client.navigate(client.url).catch(() => {});
  })());
});
