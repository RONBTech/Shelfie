/* Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE. */
// Shows return reminders pushed by the server, even when the website is closed.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: "Shelfie", body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "Return reminder", {
      body: data.body || "",
      tag: data.tag || "shelfie",
      renotify: true,
      icon: "/assets/logo.png",
      badge: "/assets/favicon.png",
      data: { url: data.url || "/" },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
      for (const w of wins) {
        if ("focus" in w) {
          w.postMessage({ open: url });
          return w.focus();
        }
      }
      return self.clients.openWindow(url);
    })
  );
});
