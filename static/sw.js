// SafeRoute.AI 서비스 워커 — 화면 파일만 저장해 두고, 경로·위험지수 같은 /api 요청은 항상 서버에 묻는다.
const CACHE = "saferoute-v61";
const SHELL = [
  "/",
  "/static/style.css?v=61",
  "/static/basemap.js?v=61",
  "/static/app.js?v=61",
  "/static/navview.js?v=61",
  "/static/insights.js?v=61",
  "/static/voice.js?v=61",
  "/static/sim.js?v=61",
  "/static/simhud.js?v=61",
  "/static/faq.js?v=61",
  "/static/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.css",
  "https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/") || url.pathname.startsWith("/tiles/") || /(tile\.openstreetmap\.org|openfreemap\.org)$/.test(url.hostname)) return;
  // 화면 파일: 네트워크 우선, 안 되면 저장본 (서버를 고친 내용이 바로 반영되도록)
  e.respondWith(
    fetch(e.request)
      .then((r) => {
        if (r.ok) caches.open(CACHE).then((c) => c.put(e.request, r.clone()));
        return r;
      })
      // 서버가 꺼져 있으면 화면 대신 안내를 보인다. 경로 비교는 서버 없이는 안 되고, 옛 저장본은 글자만 깨진 채 나온다.
      .catch(() => (e.request.mode === "navigate" ? offlinePage() : caches.match(e.request, { ignoreSearch: true })))
  );
});

function offlinePage() {
  const html = `<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>SafeRoute.AI 서버 꺼짐</title>
<body style="margin:0;padding:32px 20px;background:#f5f7f4;color:#17221c;font:16px/1.7 Pretendard,'Noto Sans KR','Malgun Gothic',sans-serif">
<h1 style="font-size:22px;margin:0 0 12px">서버에 연결되지 않습니다</h1>
<p>SafeRoute.AI 서버가 꺼져 있거나 이 기기에서 닿지 않습니다.</p>
<p>PC에서 safe-route 폴더를 열고 아래 명령으로 서버를 켠 뒤, 이 페이지를 새로고침하세요.</p>
<pre style="background:#fff;border:1px solid #d8d0c0;border-radius:6px;padding:12px;white-space:pre-wrap">python -m uvicorn app.main:app --port 8000</pre>
<button onclick="location.reload()" style="font:inherit;padding:10px 18px;border:0;border-radius:6px;background:#14382b;color:#fff">새로고침</button>
</body></html>`;
  return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8" } });
}
