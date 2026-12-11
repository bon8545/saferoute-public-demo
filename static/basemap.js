// SafeRoute.AI 경로 비교 지도 — MapLibre GL 하나로 그린다 (3D 주행 지도 navview.js와 같은 엔진).
// 배경: 기본 OpenStreetMap, 서버에 브이월드 키가 있으면 국가 공식 배경지도(회색·일반·위성)를 서버 중계(/tiles/vworld)로 쓴다.
// 위에 얹는 것: 다른 후보 경로(회색) · 선택 경로(위험 등급 색) · 사고 점 · 출발/도착 · 내 위치 · TAAS 다발지점.
// app.js·insights.js는 이 파일의 함수(mapTo, mapFit, mapSet …)만 부르고 MapLibre를 직접 다루지 않는다.

const MAP_ORIGIN = location.origin;
const VW = (layer, ext) => [`${MAP_ORIGIN}/tiles/vworld/${layer}/{z}/{y}/{x}.${ext}`];
const VW_CREDIT = '&copy; <a href="https://www.vworld.kr" target="_blank" rel="noopener">브이월드</a>(국토교통부)';
const EMPTY_FC = { type: "FeatureCollection", features: [] };

const map = new maplibregl.Map({
  container: "map",
  center: [127.0, 37.45],
  zoom: 10,
  maxZoom: 19,
  attributionControl: { compact: true },
  dragRotate: false, // 비교 지도는 북쪽 위 평면으로 둔다 (회전·기울이기는 3D 주행 지도에서)
  pitchWithRotate: false,
  style: {
    version: 8,
    sources: {
      osm: { type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 19, attribution: "&copy; OpenStreetMap contributors" },
      "vw-white": { type: "raster", tiles: VW("white", "png"), tileSize: 256, minzoom: 6, maxzoom: 19, attribution: VW_CREDIT },
      "vw-base": { type: "raster", tiles: VW("Base", "png"), tileSize: 256, minzoom: 6, maxzoom: 19, attribution: VW_CREDIT },
      "vw-sat": { type: "raster", tiles: VW("Satellite", "jpeg"), tileSize: 256, minzoom: 6, maxzoom: 19, attribution: VW_CREDIT },
      "vw-hybrid": { type: "raster", tiles: VW("Hybrid", "png"), tileSize: 256, minzoom: 6, maxzoom: 19, attribution: VW_CREDIT },
      routes: { type: "geojson", data: EMPTY_FC },
      sel: { type: "geojson", data: EMPTY_FC },
      risk: { type: "geojson", data: EMPTY_FC },
      acc: { type: "geojson", data: EMPTY_FC },
      me: { type: "geojson", data: EMPTY_FC },
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#e9eeea" } },
      { id: "base-osm", type: "raster", source: "osm" },
      { id: "base-gray", type: "raster", source: "vw-white", layout: { visibility: "none" } },
      { id: "base-base", type: "raster", source: "vw-base", layout: { visibility: "none" } },
      { id: "base-sat", type: "raster", source: "vw-sat", layout: { visibility: "none" } },
      { id: "base-hybrid", type: "raster", source: "vw-hybrid", layout: { visibility: "none" } },
      // 다른 후보 경로 (누르면 그 경로를 고른다)
      { id: "routes-other", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#7c8798", "line-width": 4, "line-opacity": 0.55 } },
      { id: "routes-hit", type: "line", source: "routes", paint: { "line-color": "#000", "line-width": 14, "line-opacity": 0 } }, // 누르기 쉬운 넓은 영역
      // 선택 경로: 바깥 테두리 → 위험지수가 없으면 단색, 있으면 등급 색 구간
      { id: "sel-halo", type: "line", source: "sel", filter: ["==", ["get", "kind"], "halo"], layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#14382b", "line-width": 9, "line-opacity": 0.25 } },
      { id: "sel-plain", type: "line", source: "sel", filter: ["==", ["get", "kind"], "plain"], layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#2f7a57", "line-width": 5 } },
      { id: "sel-risk", type: "line", source: "risk", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": 5, "line-opacity": 0.95 } },
      // 사고 점 (사망 사고 빨강)
      { id: "acc", type: "circle", source: "acc",
        paint: { "circle-radius": 5, "circle-color": ["case", ["get", "dead"], "#d63a3a", "#14382b"], "circle-opacity": 0.9, "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.5 } },
      // 내 위치: 정확도 원 + 파란 점 (지도 앱 관례대로 파랑)
      { id: "me-acc", type: "fill", source: "me", filter: ["==", ["get", "kind"], "acc"], paint: { "fill-color": "#2b6cb0", "fill-opacity": 0.12 } },
      { id: "me-acc-line", type: "line", source: "me", filter: ["==", ["get", "kind"], "acc"], paint: { "line-color": "#2b6cb0", "line-width": 1, "line-opacity": 0.6 } },
      { id: "me-dot", type: "circle", source: "me", filter: ["==", ["get", "kind"], "dot"],
        paint: { "circle-radius": 8, "circle-color": "#2b6cb0", "circle-stroke-color": "#ffffff", "circle-stroke-width": 3 } },
    ],
  },
});
map.touchZoomRotate.disableRotation();
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");

let mapLoaded = false;
const mapQueue = [];
map.on("load", () => { mapLoaded = true; mapQueue.splice(0).forEach((fn) => fn()); });
const whenMap = (fn) => (mapLoaded ? fn() : mapQueue.push(fn));

// ---------- 기본 조작 ----------
function mapTo(lat, lon, zoom) {
  map.jumpTo({ center: [lon, lat], zoom: zoom ?? map.getZoom() });
}

// [경도, 위도] 점들이 다 보이게 맞춘다
function mapFit(points, padding = 30) {
  if (!points.length) return;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of points) {
    if (x < x0) x0 = x; if (x > x1) x1 = x;
    if (y < y0) y0 = y; if (y > y1) y1 = y;
  }
  map.fitBounds([[x0, y0], [x1, y1]], { padding, duration: 0, maxZoom: 16 });
}

function mapSet(source, features) {
  whenMap(() => map.getSource(source).setData({ type: "FeatureCollection", features }));
}

const lineFeature = (coords, props = {}) => ({ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: coords } });
const pointFeature = (lon, lat, props = {}) => ({ type: "Feature", properties: props, geometry: { type: "Point", coordinates: [lon, lat] } });

// ---------- 배경 바꾸기 ----------
const BASES = { osm: ["base-osm"], gray: ["base-gray"], base: ["base-base"], sat: ["base-sat", "base-hybrid"] };
let mapBaseName = "osm";
function mapBase(name) {
  mapBaseName = name;
  whenMap(() => {
    for (const [k, ids] of Object.entries(BASES)) ids.forEach((id) => map.setLayoutProperty(id, "visibility", k === name ? "visible" : "none"));
  });
  document.querySelectorAll(".base-switch button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.base === name)));
}

// 브이월드 키가 있으면 회색 지도로 바꾸고 회색·일반·위성 전환 버튼을 단다 (브이월드는 6단계부터)
function mapUseVworld() {
  map.setMinZoom(6);
  const box = document.createElement("div");
  box.className = "maplibregl-ctrl maplibregl-ctrl-group base-switch";
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", "배경지도");
  box.innerHTML = [["gray", "회색"], ["base", "일반"], ["sat", "위성"]]
    .map(([k, t]) => `<button type="button" data-base="${k}" aria-pressed="false" title="${t} 지도">${t}</button>`).join("");
  box.addEventListener("click", (e) => { const b = e.target.closest("button[data-base]"); if (b) mapBase(b.dataset.base); });
  mapControl("top-right", box);
  mapBase("gray"); // 회색 지도 위에 위험 등급 색이 가장 잘 보인다
}

function mapControl(position, el) {
  map.addControl({ onAdd: () => el, onRemove: () => el.remove() }, position);
  return el;
}

// 버튼 묶음 (내 위치 · 경로 전체 보기)
function mapButtons(defs) {
  const box = document.createElement("div");
  box.className = "maplibregl-ctrl maplibregl-ctrl-group";
  for (const d of defs) {
    const b = document.createElement("button");
    b.type = "button";
    b.id = d.id;
    b.className = "map-btn";
    b.title = d.label;
    b.setAttribute("aria-label", d.label);
    b.textContent = d.text;
    if (d.hidden) b.hidden = true;
    b.addEventListener("click", d.onClick);
    box.appendChild(b);
  }
  return mapControl("top-left", box);
}

// ---------- 말풍선 (마우스를 올리거나 누르면) ----------
const mapTip = new maplibregl.Popup({ closeButton: false, closeOnClick: false, className: "map-tip", offset: 10, maxWidth: "280px" });
for (const id of ["sel-risk", "acc", "me-dot", "routes-hit"]) {
  map.on("mousemove", id, (e) => {
    const tip = e.features[0]?.properties?.tip;
    map.getCanvas().style.cursor = id === "routes-hit" ? "pointer" : "";
    if (tip) mapTip.setLngLat(e.lngLat).setText(tip).addTo(map);
  });
  map.on("mouseleave", id, () => { map.getCanvas().style.cursor = ""; mapTip.remove(); });
}
// 터치에서는 누르면 말풍선
map.on("click", (e) => {
  const f = map.queryRenderedFeatures(e.point, { layers: ["acc", "sel-risk", "me-dot"] })[0];
  if (f?.properties?.tip) mapTip.setLngLat(e.lngLat).setText(f.properties.tip).addTo(map);
  else mapTip.remove();
});
let mapOnRoute = null; // app.js가 넣는다: 다른 후보 경로를 누르면 그 경로를 고른다
map.on("click", "routes-hit", (e) => { const id = e.features[0]?.properties?.id; if (id && mapOnRoute) mapOnRoute(id); });

// ---------- HTML 표시 (출발·도착, TAAS) ----------
const mapMarkerGroups = {};
function mapMarkers(group, items) {
  (mapMarkerGroups[group] || []).forEach((m) => m.remove());
  mapMarkerGroups[group] = items.map(({ lon, lat, el, anchor = "center", popup }) => {
    const m = new maplibregl.Marker({ element: el, anchor }).setLngLat([lon, lat]);
    if (popup) m.setPopup(new maplibregl.Popup({ offset: 14, closeButton: false, className: "map-tip" }).setText(popup));
    return m.addTo(map);
  });
}

function pinElement(text) {
  const el = document.createElement("div");
  el.className = "map-pin"; // 바깥 요소는 MapLibre가 위치를 잡으므로(position:absolute) 모양은 안쪽 span에만 준다
  el.innerHTML = `<span class="map-pin-label">${text}</span>`;
  return el;
}

// 반지름 r m 원을 다각형으로 (정확도 원)
function circlePolygon(lon, lat, r, n = 48) {
  const pts = [];
  const dLat = r / 110540, dLon = r / (111320 * Math.cos((lat * Math.PI) / 180));
  for (let i = 0; i <= n; i++) {
    const t = (i / n) * 2 * Math.PI;
    pts.push([lon + dLon * Math.cos(t), lat + dLat * Math.sin(t)]);
  }
  return { type: "Feature", properties: { kind: "acc" }, geometry: { type: "Polygon", coordinates: [pts] } };
}

function mapDrawMe(h) {
  if (!h) return mapSet("me", []);
  mapSet("me", [
    circlePolygon(h.lon, h.lat, Math.max(h.acc, 5)),
    pointFeature(h.lon, h.lat, { kind: "dot", tip: `현재 위치 (정확도 ±${Math.round(h.acc)}m)` }),
  ]);
}
