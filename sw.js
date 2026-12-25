// ホーム画面に追加できるようにするための最小限の仕組み（何も保存しない）
// 画面（index.html）はいつもネットから最新を読む：ブラウザの一時保存（最大10分）のせいで古い画面が出ないように
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const r = e.request;
  if (r.mode !== "navigate" || r.method !== "GET") return;
  e.respondWith(fetch(r.url, {cache: "no-store", credentials: "same-origin"}).catch(() => fetch(r)));
});
