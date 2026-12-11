/* KALYTRON Learning Web Push service worker */
'use strict';
self.addEventListener('install', event => { self.skipWaiting(); });
self.addEventListener('activate', event => { event.waitUntil(self.clients.claim()); });
self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; }
  catch (_) { data = { title: 'KALYTRON Learning', body: event.data ? event.data.text() : 'Nouvelle notification' }; }
  const title = String(data.title || 'KALYTRON Learning').slice(0, 180);
  const body = String(data.body || 'Tu as une nouvelle notification.').slice(0, 240);
  const rawUrl = typeof data.url === 'string' ? data.url : '/notifications';
  const url = rawUrl.startsWith('/') && !rawUrl.startsWith('//') ? rawUrl : '/notifications';
  event.waitUntil((async () => {
    // Avoid stacking an operating-system notification on top of the in-app toast when
    // KALYTRON Learning is already visible. The page's live stream/poller updates its UI.
    const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const appVisible = clients.some(client => {
      if (client.visibilityState !== 'visible') return false;
      try {
        const clientUrl = new URL(client.url);
        return clientUrl.origin === self.location.origin && !['/login', '/register'].includes(clientUrl.pathname);
      } catch (_) { return false; }
    });
    if (appVisible) return;
    return self.registration.showNotification(title, {
      body, icon: '/static/favicon.svg', badge: '/static/favicon.svg',
      tag: 'campus-numerique-' + title.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 40),
      data: { url }, renotify: false
    });
  })());
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const rawUrl = event.notification && event.notification.data && event.notification.data.url;
  const target = new URL(typeof rawUrl === 'string' && rawUrl.startsWith('/') && !rawUrl.startsWith('//') ? rawUrl : '/notifications', self.location.origin).href;
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(clients => {
    for (const client of clients) {
      if (new URL(client.url).origin === self.location.origin) {
        // Let the authenticated tab append its in-tab marker before navigation.
        client.postMessage({ type: 'campus-navigate', url: target });
        return client.focus();
      }
    }
    // A fresh window has no tab marker and correctly requires a new sign-in.
    return self.clients.openWindow(target);
  }));
});
