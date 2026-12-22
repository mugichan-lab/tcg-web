// ホーム画面に追加できるようにするための最小限の仕組み（何も保存しない・そのままネットから読む）
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
