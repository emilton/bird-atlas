"use strict";
self.addEventListener("push", event => {
  let data;
  try { data = event.data.json(); } catch { data = {}; }
  event.waitUntil(self.registration.showNotification(data.title || "Bird Atlas", {
    body: data.body || "A starred bird was recorded. Tap to open Bird Atlas.",
    tag: data.tag || "bird-atlas", icon: "/assets/norcar.png",
    data: {url: data.url || "/#station/day"}
  }));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  let url = new URL(event.notification.data?.url || "/#station/day", self.location.origin);
  if (url.origin !== self.location.origin) url = new URL("/", self.location.origin);
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: "window", includeUncontrolled: true});
    const client = windows.find(item => new URL(item.url).origin === url.origin);
    if (client) {
      const navigated = await client.navigate(url.href);
      if (navigated) return navigated.focus();
    }
    return self.clients.openWindow(url.href);
  })());
});
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
