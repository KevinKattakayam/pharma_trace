import { clientsClaim } from 'workbox-core';
import { createHandlerBoundToURL, precacheAndRoute } from 'workbox-precaching';
import { NavigationRoute, registerRoute } from 'workbox-routing';

self.skipWaiting();
clientsClaim();

// Static build assets only. Authenticated APIs, uploaded images and reports are never cached
// or replayed by the service worker. Offline OCR does not imply offline verification.
precacheAndRoute(self.__WB_MANIFEST || []);
// The SPA shell is public and contains no verification data. Private API routes
// remain network-only; this enables cached OCR on a directly opened scan route.
registerRoute(new NavigationRoute(createHandlerBoundToURL('/index.html'), {
  denylist: [/^\/api\//],
}));

self.addEventListener('activate', event => {
  event.waitUntil(Promise.all(['api-get-cache', 'api-verify-cache', 'openfda-cache'].map(name => caches.delete(name))));
});

// ═══════════════════════════════════════════════
// Web Push Notifications
// ═══════════════════════════════════════════════

self.addEventListener('push', function(event) {
  if (event.data) {
    try {
      const data = event.data.json();
      const title = data.title || 'PharmaTrace Update';
      const options = {
        body: data.body || 'You have a new alert regarding your medication.',
        icon: '/icons/icon-192x192.png',
        badge: '/icons/icon-192x192.png',
        vibrate: [100, 50, 100],
        data: {
          url: data.url || '/'
        }
      };

      event.waitUntil(self.registration.showNotification(title, options));
    } catch (err) {
      console.error('Push event data was not JSON:', err);
    }
  }
});

self.addEventListener('notificationclick', function(event) {
  event.notification.close();
  const urlToOpen = event.notification.data?.url || '/';
  
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function(clientList) {
      for (let i = 0; i < clientList.length; i++) {
        let client = clientList[i];
        if (client.url.includes(urlToOpen) && 'focus' in client) {
          return client.focus();
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(urlToOpen);
      }
    })
  );
});
