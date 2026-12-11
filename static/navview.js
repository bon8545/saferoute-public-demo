// SafeRoute.AI 주행 화면 지도 — 모의 주행·주행 안내 중에만 쓰는 3D 기울임·진행 방향 위쪽 지도.
// 경로 비교 화면은 같은 MapLibre의 평면 지도(basemap.js)를 쓰고, 주행할 때만 이 3D 지도로 바꿔 보여준다.
// 지도: OpenFreeMap(OpenStreetMap 기반 벡터 타일, 키 없음) + MapLibre GL.
const NAV_STYLES = {
  day: "https://tiles.openfreemap.org/styles/liberty",
  night: "https://tiles.openfreemap.org/styles/dark",
};

// 이 기기에서 고른 보기 설정 (차량 모양, 지도 밝기: auto 해 위치에 따라 / day / night)
const PREFS_KEY = "saferoute.navprefs.v1";
function loadPrefs() {
  try { return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}") || {}; } catch { return {}; }
}
function savePrefs() {
  try { localStorage.setItem(PREFS_KEY, JSON.stringify({ car: nav.car, theme: nav.theme })); } catch { /* 저장 못 해도 동작에는 지장 없음 */ }
}

const prefs = loadPrefs();
const nav = {
  map: null, ready: null, el: null, carAt: null, heading: null, three: true, userZoom: null,
  car: prefs.car || "sedan", data: null,
  // 예전 판은 주간/야간만 저장했다(night). 새 기본값은 자동이다.
  theme: ["auto", "day", "night"].includes(prefs.theme) ? prefs.theme : "auto",
  night: false, themeAt: 0,
};

// ---------- 지도 밝기 (TMAP처럼 해 지면 야간 지도) ----------
// 해의 고도(도). 간단한 천문 계산식이며 서울 기준 일출·일몰 시각과 1분 안팎으로 맞는다.
function sunAltitude(lon, lat, date = new Date()) {
  const rad = Math.PI / 180;
  const d = date.getTime() / 86400000 + 2440587.5 - 2451545.0; // 2000-01-01 12시(UTC)부터 지난 날 수
  const g = (357.529 + 0.98560028 * d) * rad;
  const L = (280.459 + 0.98564736 * d + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * rad;
  const e = (23.439 - 0.00000036 * d) * rad;
  const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L));
  const dec = Math.asin(Math.sin(e) * Math.sin(L));
  const gmst = (18.697374558 + 24.06570982441908 * d) % 24;
  const h = (gmst * 15 + lon) * rad - ra;
  return Math.asin(Math.sin(lat * rad) * Math.sin(dec) + Math.cos(lat * rad) * Math.cos(dec) * Math.cos(h)) / rad;
}

// 해가 지평선 아래(일몰 후~일출 전)면 야간 지도
function wantNight(lonlat = [127, 37.5]) {
  if (nav.theme !== "auto") return nav.theme === "night";
  return sunAltitude(lonlat[0], lonlat[1]) < -0.833;
}

// ---------- 차량 모양 (위에서 내려다본 모습, 위쪽이 진행 방향) ----------
// model: static/models/의 3D 모델(Kenney Car Kit, CC0). body·trim은 모델을 못 불러올 때 그리는 단순 입체의 색,
// box는 그때 쓸 단순 입체 모양.
const CARS = {
  arrow: { name: "화살표" },
  sedan: { name: "빨간 세단", model: "sedan", body: "#e8553a", trim: "#b8402b" },
  sports: { name: "스포츠카", model: "sedan-sports", body: "#e0322f", trim: "#a61f1d", box: "sports" },
  suv: { name: "초록 SUV", model: "suv", body: "#3f9a5b", trim: "#5c6470", box: "suv" },
  taxi: { name: "택시", model: "taxi", body: "#f6c026", trim: "#d39e00", box: "taxi" },
  truck: { name: "픽업트럭", model: "truck", body: "#3f9a5b", trim: "#2f7a47", box: "suv" },
  van: { name: "파란 승합차", model: "van", body: "#3f63c9", trim: "#2f4ea3", box: "suv" },
  police: { name: "경찰차", model: "police", body: "#e9edf3", trim: "#4a5260" },
  ambulance: { name: "구급차", model: "ambulance", body: "#f4f5f7", trim: "#e0322f", box: "suv" },
};

function carHtml(kind) {
  const c = CARS[kind];
  if (c?.model) return `<img src="/static/models/previews/${c.model}.png" width="54" height="54" alt="" loading="lazy">`;
  return kind === "arrow" ? `<span class="nav-arrow"></span>` : carSvg(kind);
}

function carSvg(kind) {
  const c = CARS[kind] || CARS.sedan;
  const glass = "#1b2633";
  const lights = `<rect x="9" y="5" width="6" height="3" rx="1.5" fill="#fff7c2"/><rect x="25" y="5" width="6" height="3" rx="1.5" fill="#fff7c2"/>
    <rect x="9" y="64" width="6" height="3" rx="1.5" fill="#ff4d4d"/><rect x="25" y="64" width="6" height="3" rx="1.5" fill="#ff4d4d"/>`;
  const mirrors = `<rect x="1.5" y="23" width="4" height="6" rx="2" fill="${c.trim}"/><rect x="34.5" y="23" width="4" height="6" rx="2" fill="${c.trim}"/>`;
  let body;
  if (kind === "truck") {
    body = `<rect x="6" y="3" width="28" height="20" rx="6" fill="${c.body}"/>
      <path d="M10 10 Q20 6 30 10 L29 17 H11Z" fill="${glass}"/>
      <rect x="5" y="25" width="30" height="44" rx="3" fill="${c.trim}" stroke="#9aa5b4" stroke-width="1"/>
      <path d="M8 33h24M8 43h24M8 53h24" stroke="#c4ccd7" stroke-width="1.2"/>`;
  } else if (kind === "sports") {
    body = `<path d="M20 2 C29 2 34 10 35 22 L35 56 C35 66 29 70 20 70 C11 70 5 66 5 56 L5 22 C6 10 11 2 20 2Z" fill="${c.body}"/>
      <path d="M10 26 Q20 20 30 26 L28 36 H12Z" fill="${glass}"/><path d="M12 50 H28 L29 56 Q20 59 11 56Z" fill="${glass}"/>
      <rect x="17" y="3" width="2.5" height="66" fill="#fff" opacity=".85"/><rect x="21" y="3" width="2.5" height="66" fill="#fff" opacity=".85"/>`;
  } else {
    const r = kind === "suv" ? 7 : 12;
    body = `<rect x="5" y="3" width="30" height="66" rx="${r}" fill="${c.body}" stroke="rgba(0,0,0,.25)" stroke-width="1"/>
      <path d="M9 21 Q20 15 31 21 L29 31 H11Z" fill="${glass}"/><path d="M11 52 H29 L31 60 Q20 64 9 60Z" fill="${glass}"/>
      <rect x="11" y="32" width="18" height="19" rx="3" fill="${c.trim}"/>`;
    if (kind === "suv") body += `<path d="M10 33v17M30 33v17" stroke="#9aa3ae" stroke-width="1.5"/>`;
    if (kind === "taxi") body += `<rect x="13" y="38" width="14" height="7" rx="1.5" fill="#1b2633"/><text x="20" y="43.5" font-size="5" text-anchor="middle" fill="#f6c026" font-family="sans-serif" font-weight="700">TAXI</text>`;
  }
  return `<svg viewBox="0 0 40 72" width="30" height="54" aria-hidden="true">${mirrors}${body}${lights}</svg>`;
}

function navSetCar(kind) {
  nav.car = CARS[kind] ? kind : "sedan";
  savePrefs();
  loadCarModel(nav.car);
  drawCar();
}

// ---------- 3D 모델 차량 (three.js) ----------
// 주행 지도를 처음 열 때만 three.js를 불러온다(비교 화면은 필요 없다). 실패하면 아래 단순 입체로 그린다.
const THREE_URLS = [
  "https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js",
  "https://cdn.jsdelivr.net/npm/three@0.147.0/examples/js/loaders/GLTFLoader.js",
];
const MODEL_LEN = 2.55; // Kenney 세단의 앞뒤 길이(모델 단위). 이 길이가 화면에서 CAR_PX가 되게 맞춘다.
const car3d = { lib: null, models: {}, want: null };

function loadScript(src) {
  return new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = src; s.crossOrigin = "anonymous";
    s.onload = ok; s.onerror = () => fail(new Error(src));
    document.head.appendChild(s);
  });
}

function loadThree() {
  if (!car3d.lib) {
    car3d.lib = (async () => { for (const u of THREE_URLS) if (!(u.includes("GLTF") ? window.THREE?.GLTFLoader : window.THREE)) await loadScript(u); })()
      .catch((e) => { console.warn("3D 차량 도구를 못 불러와 단순 차량으로 그립니다", e); car3d.lib = null; throw e; });
  }
  return car3d.lib;
}

// 고른 차의 모델을 불러 둔다(한 번 불러온 모델은 다시 쓴다)
function loadCarModel(kind) {
  const file = CARS[kind]?.model;
  car3d.want = kind;
  if (!file || car3d.models[file]) return nav.map?.triggerRepaint();
  car3d.models[file] = "loading";
  loadThree()
    .then(() => new THREE.GLTFLoader().loadAsync(`/static/models/${file}.glb`))
    .then((g) => { car3d.models[file] = g.scene; drawCar(); }) // 그림자 크기도 모델에 맞춘다
    .catch((e) => { console.warn("차량 모델을 못 불러왔습니다", file, e); car3d.models[file] = "failed"; });
}

// 지금 그릴 수 있는 모델(아직 불러오는 중이거나 실패면 null → 단순 입체)
function carModelReady() {
  const m = car3d.models[CARS[nav.car]?.model];
  return m && typeof m === "object" ? m : null;
}

// ---------- 주행 지도의 3D 차량 ----------
// 위 SVG는 설정 상자의 고르기 그림이고, 지도 위 차량은 부품을 높이만큼 세운 입체로 직접 그린다(WebGL 사용자 레이어).
// 지도의 3D 건물 레이어(fill-extrusion)로 그리면 도심에서 건물 뒤에 묻히므로, 늘 맨 위에 보이도록 따로 그린다.
// 부품: [평면 모양(m, x 오른쪽·y 앞쪽), 바닥 높이, 윗면 높이(m), 색]. 실제 크기로 그리면 너무 작아
// 기준 배율(17)에서 화면 길이 약 60px이 되도록 키우고, 지도를 확대·축소하면 지도와 같은 비율로 커지고 작아진다
// (한 단계 확대 = 2배). 너무 작아 안 보이거나 화면을 덮지 않게 18~240px로 묶는다.
const CAR_PX = 60, CAR_REF_ZOOM = 17, CAR_MIN_PX = 18, CAR_MAX_PX = 240;
const carPx = (zoom) => Math.min(CAR_MAX_PX, Math.max(CAR_MIN_PX, CAR_PX * 2 ** (zoom - CAR_REF_ZOOM)));
const DARK = "#16191f", GLASS = "#1b2633", HEAD = "#fff7c2", TAIL = "#ff3b3b";

// 모서리를 깎은 직사각형 (폭 w, 길이 l, 깎는 길이 c, 중심 앞뒤 위치 cy)
function rr(w, l, c, cy = 0) {
  const x = w / 2, y0 = cy - l / 2, y1 = cy + l / 2;
  return [[-x + c, y0], [x - c, y0], [x, y0 + c], [x, y1 - c], [x - c, y1], [-x + c, y1], [-x, y1 - c], [-x, y0 + c]];
}
const box = (x0, y0, x1, y1) => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];

function wheels(wx, axles, w, l, top) {
  return axles.flatMap((y) => [-1, 1].map((sx) => [box(sx * wx - w / 2, y - l / 2, sx * wx + w / 2, y + l / 2), 0, top, DARK]));
}
function lights(x, front, rear, base, top) {
  return [-1, 1].flatMap((sx) => [
    [box(sx * x - 0.18, front - 0.1, sx * x + 0.18, front), base, top, HEAD],
    [box(sx * x - 0.18, rear, sx * x + 0.18, rear + 0.1), base, top, TAIL],
  ]);
}

function carParts(car) {
  const c = CARS[car] || CARS.sedan;
  const kind = c.box || car; // 모델 차는 비슷한 단순 모양으로
  if (kind === "arrow") {
    const chevron = (k) => [[0, 2.6 * k], [1.6 * k, -2 * k], [0, -1 * k], [-1.6 * k, -2 * k]];
    return [[chevron(1), 0, 0.45, "#ffffff"], [chevron(0.78), 0.45, 0.62, "#2f7a57"]];
  }
  if (kind === "truck") {
    return [
      ...wheels(1.02, [2.4, -1.6, -2.7], 0.4, 0.95, 0.95),
      [rr(2.2, 1.9, 0.3, 2.45), 0.45, 1.4, c.body],
      [rr(2.08, 1.6, 0.3, 2.45), 1.4, 2.1, GLASS],
      [rr(2.0, 1.5, 0.3, 2.4), 2.1, 2.35, c.body],
      [rr(2.4, 4.7, 0.06, -1.2), 0.6, 3.0, c.trim],
      [box(-1.2, -3.55, 1.2, -3.45), 0.6, 3.0, "#b8c2cf"], // 짐칸 뒷문
      ...lights(0.8, 3.4, -3.55, 0.7, 0.9),
    ];
  }
  if (kind === "suv") {
    return [
      ...wheels(0.86, [1.45, -1.45], 0.34, 0.8, 0.8),
      [rr(1.9, 4.7, 0.3), 0.35, 1.1, c.body],
      [rr(1.72, 3.0, 0.2, -0.3), 1.1, 1.62, GLASS],
      [rr(1.62, 2.8, 0.2, -0.35), 1.62, 1.72, c.body],
      [box(-0.74, -1.6, -0.62, 0.9), 1.72, 1.8, c.trim], [box(0.62, -1.6, 0.74, 0.9), 1.72, 1.8, c.trim], // 지붕 레일
      ...lights(0.65, 2.35, -2.35, 0.7, 0.9),
    ];
  }
  if (kind === "sports") {
    return [
      ...wheels(0.86, [1.4, -1.4], 0.34, 0.72, 0.62),
      [rr(1.9, 4.5, 0.6), 0.2, 0.7, c.body],
      [rr(1.42, 1.7, 0.4, -0.2), 0.7, 1.05, GLASS],
      [rr(1.26, 1.1, 0.3, -0.25), 1.05, 1.1, c.body],
      [box(-0.26, 0.65, -0.1, 2.2), 0.7, 0.73, "#ffffff"], [box(0.1, 0.65, 0.26, 2.2), 0.7, 0.73, "#ffffff"], // 줄무늬
      [box(-0.26, -0.8, -0.1, 0.3), 1.1, 1.12, "#ffffff"], [box(0.1, -0.8, 0.26, 0.3), 1.1, 1.12, "#ffffff"],
      ...lights(0.68, 2.25, -2.25, 0.4, 0.58),
    ];
  }
  const parts = [ // 세단·택시
    ...wheels(0.82, [1.35, -1.35], 0.32, 0.72, 0.68),
    [rr(1.8, 4.6, 0.45), 0.3, 0.95, c.body],
    [rr(1.56, 2.3, 0.35, -0.15), 0.95, 1.38, GLASS],
    [rr(1.44, 1.7, 0.3, -0.2), 1.38, 1.46, c.body],
    ...lights(0.6, 2.3, -2.3, 0.6, 0.78),
  ];
  if (kind === "taxi") parts.push([box(-0.36, -0.4, 0.36, 0), 1.46, 1.7, GLASS], [box(-0.36, -0.4, 0.36, 0), 1.7, 1.74, "#fff4c2"]);
  return parts;
}

// 모델의 바닥 윤곽(그림자용). 모델 좌표는 +Y가 위, -Z가 앞(전조등 쪽), +X가 오른쪽.
function modelOutline(model) {
  if (!model.userData.outline) {
    const b = new THREE.Box3().setFromObject(model), f = 4.6 / MODEL_LEN;
    const w = (b.max.x - b.min.x) * f, l = (b.max.z - b.min.z) * f;
    model.userData.outline = rr(w * 0.95, l * 0.97, Math.min(w, l) * 0.25, (-(b.max.z + b.min.z) / 2) * f);
  }
  return model.userData.outline;
}

// 지금 위치·방향·배율로 차량 도형을 다시 그린다 (지도 회전·확대가 바뀔 때도)
function drawCar() {
  const m = nav.map, src = m?.getSource("nav-car");
  if (!src) return;
  if (!nav.carAt) {
    nav.carMesh = null;
    m.triggerRepaint();
    return src.setData({ type: "FeatureCollection", features: [] });
  }
  const [lon, lat] = nav.carAt;
  const cosLat = Math.cos((lat * Math.PI) / 180);
  const mpp = (156543.03 * cosLat) / 2 ** m.getZoom(); // 화면 1px의 실제 m
  const k = (carPx(m.getZoom()) * mpp) / 4.6; // 세단 길이 4.6m가 화면에서 carPx가 되도록
  const h = ((nav.heading || 0) * Math.PI) / 180, cos = Math.cos(h), sin = Math.sin(h);
  const toLonLat = ([x, y]) => {
    const e = (x * cos + y * sin) * k, n = (-x * sin + y * cos) * k;
    return [lon + e / (111320 * cosLat), lat + n / 111320];
  };
  const model = carModelReady();
  // 그림자: 모델은 실제 바닥 크기(모델 단위 → 세단 4.6m 기준 m)로, 단순 입체는 정해 둔 크기로
  const outline = nav.car === "arrow" ? carParts("arrow")[0][0]
    : model ? modelOutline(model) : rr(2.1, 5.0, 0.6);
  src.setData({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[...outline, outline[0]].map(toLonLat)] } });

  // 입체: 차량 중심 기준 메르카토르 좌표(작은 값이라 float32로도 떨리지 않는다)
  const c0 = maplibregl.MercatorCoordinate.fromLngLat([lon, lat]);
  const u = c0.meterInMercatorCoordinateUnits() * k;
  nav.carPose = { center: [c0.x, c0.y], s: (u * 4.6) / MODEL_LEN, h }; // 모델 1단위 = 메르카토르 s
  const at = ([x, y], z) => [(x * cos + y * sin) * u, -(-x * sin + y * cos) * u, z * u]; // 메르카토르 y는 남쪽이 +
  const v = [];
  const tri = (a, b, c, ca, cb, cc) => v.push(...a, ...ca, ...b, ...cb, ...c, ...cc);
  for (const [pts, base, top, color] of carParts(nav.car)) {
    const rgb = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16) / 255);
    const tone = (s) => rgb.map((x) => Math.min(1, x * s));
    const area = pts.reduce((a, p, i) => { const q = pts[(i + 1) % pts.length]; return a + p[0] * q[1] - q[0] * p[1]; }, 0);
    const sign = area > 0 ? 1 : -1; // 반시계면 바깥 법선이 (dy, -dx)
    pts.forEach((p, i) => {
      const q = pts[(i + 1) % pts.length];
      const len = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1;
      const nx = (sign * (q[1] - p[1])) / len, ny = (sign * -(q[0] - p[0])) / len;
      // 카메라가 차 뒤 위에 있으므로 뒷면은 밝게, 옆면은 어둡게, 아래로 갈수록 조금 더 어둡게
      const s = 0.62 + 0.2 * Math.max(0, -ny) + 0.12 * Math.max(0, ny) + 0.05 * nx;
      const lo = tone(s * 0.82), hi = tone(s);
      const p0 = at(p, base), q0 = at(q, base), p1 = at(p, top), q1 = at(q, top);
      tri(p0, q0, q1, lo, lo, hi);
      tri(p0, q1, p1, lo, hi, hi);
    });
    const lid = tone(1.06), t0 = at(pts[0], top);
    for (let i = 1; i < pts.length - 1; i++) tri(t0, at(pts[i], top), at(pts[i + 1], top), lid, lid, lid);
  }
  nav.carMesh = { center: [c0.x, c0.y], data: new Float32Array(v), dirty: true };
  m.triggerRepaint();
}

// 차량 입체를 그리는 WebGL 사용자 레이어. 깊이를 지우고 그려 건물·글자보다 늘 위에 보인다(TMAP처럼).
function carLayer() {
  let prog, buf, aPos, aCol, uMat, three = null, theMap;

  // three.js가 지도와 같은 WebGL 화면에 모델을 그린다. 문제가 생기면 false → 단순 입체로 그린다.
  function drawModel(gl, T, model) {
    try {
      if (!three) {
        const renderer = new THREE.WebGLRenderer({ canvas: theMap.getCanvas(), context: gl, antialias: true });
        renderer.autoClear = false;
        renderer.outputEncoding = THREE.sRGBEncoding;
        const scene = new THREE.Scene();
        scene.add(new THREE.HemisphereLight(0xffffff, 0x80868f, 0.95));
        const sun = new THREE.DirectionalLight(0xffffff, 0.85);
        sun.position.set(1.5, 4, 3); // 차 뒤 위쪽(카메라 쪽)에서 비춘다
        scene.add(sun);
        three = { renderer, scene, camera: new THREE.Camera(), model: null };
      }
      if (three.model !== model) {
        if (three.model) three.scene.remove(three.model);
        three.scene.add(model);
        three.model = model;
      }
      // 모델 좌표(+Y 위, -Z 앞, +X 오른쪽) → 메르카토르(x 동쪽, y 남쪽, z 위). h는 북쪽에서 시계 방향.
      const { s, h } = nav.carPose, c = Math.cos(h), n = Math.sin(h);
      const R = new THREE.Matrix4().set(
        s * c, 0, -s * n, 0,
        s * n, 0, s * c, 0,
        0, s, 0, 0,
        0, 0, 0, 1);
      three.camera.projectionMatrix.fromArray(T).multiply(R);
      three.renderer.resetState();
      three.renderer.clearDepth(); // 건물·글자보다 늘 위에
      three.renderer.render(three.scene, three.camera);
      // three.js가 바꿔 둔 WebGL 상태를 되돌리고, 지도에도 상태를 다시 맞추라고 알린다
      // (안 하면 다음 장면부터 지도 레이어 일부 — 단속카메라 표지 등 — 가 그려지지 않는다)
      three.renderer.resetState();
      theMap.painter?.context?.setDirty?.();
      return true;
    } catch (e) {
      console.warn("3D 차량을 그리지 못해 단순 차량으로 바꿉니다", e);
      car3d.models[CARS[nav.car]?.model] = "failed";
      return false;
    }
  }

  return {
    id: "nav-car-3d", type: "custom", renderingMode: "3d",
    onAdd(map, gl) {
      theMap = map;
      const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
      prog = gl.createProgram();
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, "uniform mat4 m; attribute vec3 p; attribute vec3 c; varying vec3 vc; void main(){ vc = c; gl_Position = m * vec4(p, 1.0); }"));
      gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, "precision mediump float; varying vec3 vc; void main(){ gl_FragColor = vec4(vc, 1.0); }"));
      gl.linkProgram(prog);
      aPos = gl.getAttribLocation(prog, "p");
      aCol = gl.getAttribLocation(prog, "c");
      uMat = gl.getUniformLocation(prog, "m");
      buf = gl.createBuffer();
      if (nav.carMesh) nav.carMesh.dirty = true;
    },
    onRemove() {
      three?.renderer.dispose();
      three = null;
    },
    render(gl, arg) {
      const mesh = nav.carMesh;
      if (!mesh || !nav.carAt || !mesh.data.length) return;
      const M = arg.length === 16 ? arg : arg.defaultProjectionData?.mainMatrix || arg.modelViewProjectionMatrix; // 판마다 넘기는 모양이 다르다
      const [cx, cy] = mesh.center;
      const T = Array.from(M);
      for (let i = 0; i < 4; i++) T[12 + i] = M[i] * cx + M[4 + i] * cy + M[12 + i]; // 행렬 × 차량 중심으로 옮기기
      const model = nav.car !== "arrow" && carModelReady();
      if (model && drawModel(gl, T, model)) return;
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      if (mesh.dirty) { gl.bufferData(gl.ARRAY_BUFFER, mesh.data, gl.DYNAMIC_DRAW); mesh.dirty = false; }
      gl.enableVertexAttribArray(aPos);
      gl.enableVertexAttribArray(aCol);
      gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 24, 0);
      gl.vertexAttribPointer(aCol, 3, gl.FLOAT, false, 24, 12);
      gl.uniformMatrix4fv(uMat, false, new Float32Array(T));
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.depthMask(true);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      gl.disable(gl.CULL_FACE);
      gl.disable(gl.BLEND);
      gl.drawArrays(gl.TRIANGLES, 0, mesh.data.length / 6);
    },
  };
}

// 진행 속도에 따라 TMAP처럼 저속에서는 가까이, 고속에서는 조금 멀리 본다
function navZoomFor(kmh) {
  if (kmh == null) return 17;
  if (kmh < 40) return 17.5;
  if (kmh < 80) return 16.8;
  return 16.2;
}

// 스타일을 불러올 때마다(처음, 주간↔야간 전환) 한국어 지명·3D 건물·경로 레이어를 다시 얹는다
function setupStyle() {
  const m = nav.map;
  for (const l of m.getStyle().layers) {
    if (l.type === "symbol" && m.getLayoutProperty(l.id, "text-field")) {
      m.setLayoutProperty(l.id, "text-field", ["coalesce", ["get", "name:ko"], ["get", "name"]]);
    }
  }
  if (m.getLayer("building-3d")) {
    m.setPaintProperty("building-3d", "fill-extrusion-opacity", 0.45); // 건물이 경로선을 가리지 않도록
  } else {
    // 야간 지도에는 3D 건물이 없어 같은 타일의 건물 높이로 만든다
    const flat = m.getStyle().layers.find((l) => l["source-layer"] === "building");
    if (flat) {
      const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
      m.addLayer({ id: "building-3d", type: "fill-extrusion", source: flat.source, "source-layer": "building", minzoom: 14,
        paint: { "fill-extrusion-color": "#2c3340", "fill-extrusion-height": ["coalesce", ["get", "render_height"], 8],
          "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0], "fill-extrusion-opacity": 0.6 } }, firstSymbol);
    }
  }

  const night = nav.night;
  const ink = night ? "#ffffff" : "#14382b";
  const halo = night ? "#111418" : "#ffffff";
  const empty = { type: "FeatureCollection", features: [] };
  for (const id of ["nav-route", "nav-risk", "nav-spots", "nav-acc"]) m.addSource(id, { type: "geojson", data: empty });
  m.addLayer({ id: "nav-route-casing", type: "line", source: "nav-route", layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": night ? "#000000" : "#14382b", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 6, 18, 24], "line-opacity": 0.6 } });
  m.addLayer({ id: "nav-route-line", type: "line", source: "nav-route", layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": night ? "#7fd1a8" : "#2f7a57", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 4, 18, 18] } });
  m.addLayer({ id: "nav-risk-line", type: "line", source: "nav-risk", layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": ["get", "color"], "line-width": ["interpolate", ["linear"], ["zoom"], 12, 4, 18, 18] } });
  // 개별 사고 지점: 사망 사고는 빨강, 그 외는 남색(야간은 흰색). 가까이 볼수록 크게.
  m.addLayer({ id: "nav-acc-dot", type: "circle", source: "nav-acc",
    paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 3, 14, 5, 18, 9],
      "circle-color": ["case", [">", ["get", "dead"], 0], "#e53e3e", night ? "#e2e8f0" : "#14382b"],
      "circle-stroke-color": night ? "#111418" : "#fff", "circle-stroke-width": 1.5 } });
  m.addLayer({ id: "nav-acc-label", type: "symbol", source: "nav-acc", minzoom: 15,
    layout: { "text-field": ["get", "label"], "text-size": 11, "text-offset": [0, 1.1], "text-anchor": "top", "text-optional": true },
    paint: { "text-color": ["case", [">", ["get", "dead"], 0], "#ff6b6b", ink], "text-halo-color": halo, "text-halo-width": 1.5 } });
  m.addLayer({ id: "nav-spots-circle", type: "circle", source: "nav-spots",
    paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 12, 6, 18, 18], "circle-color": "rgba(229,62,62,0.18)",
      "circle-stroke-color": "#e53e3e", "circle-stroke-width": 2, "circle-pitch-alignment": "map" } });
  m.addLayer({ id: "nav-spots-label", type: "symbol", source: "nav-spots",
    layout: { "text-field": ["get", "label"], "text-size": 13, "text-offset": [0, -1.6], "text-allow-overlap": true },
    paint: { "text-color": "#ff5a5a", "text-halo-color": halo, "text-halo-width": 2 } });
  // 3D 차량은 맨 위에 얹는다 (그림자는 바닥에 깔리는 반투명 면)
  m.addSource("nav-car", { type: "geojson", data: empty });
  m.addLayer({ id: "nav-car-shadow", type: "fill", source: "nav-car", paint: { "fill-color": "#000000", "fill-opacity": night ? 0.5 : 0.25 } });
  m.addLayer(carLayer());
  if (nav.data) setOverlayData();
  drawCar();
}

function navInit() {
  if (nav.ready) return nav.ready;
  nav.el = $("#nav");
  nav.map = new maplibregl.Map({
    container: nav.el,
    style: NAV_STYLES[nav.night ? "night" : "day"],
    center: [127, 37.5],
    zoom: 16,
    pitch: 60,
    maxPitch: 70,
    attributionControl: { compact: true },
    // 한글 글리프는 브라우저 글꼴로 그린다 (타일 서버 글꼴에는 한글이 없을 수 있다)
    localIdeographFontFamily: "'Pretendard', 'Noto Sans KR', 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif",
  });
  const m = nav.map;
  loadCarModel(nav.car);
  m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
  // 사용자가 직접 확대·축소하면 그 배율을 유지한다
  m.on("zoomend", (e) => { if (e.originalEvent) nav.userZoom = m.getZoom(); });
  // 마우스 휠 확대·축소. 지도 기본 휠 확대는 여러 프레임에 걸쳐 움직이는데,
  // 주행 중에는 매 프레임 카메라를 다시 맞추느라 그 움직임이 끊겨 휠이 먹지 않는다. 그래서 휠 배율을 직접 정한다.
  m.scrollZoom.disable();
  nav.el.addEventListener("wheel", (e) => {
    e.preventDefault();
    const px = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaY; // 줄 단위로 오는 휠은 픽셀로 바꾼다
    const z = Math.min(19.5, Math.max(9, (nav.userZoom ?? m.getZoom()) - px / 200)); // 휠 한 칸(약 100px) = 0.5단계
    nav.userZoom = z;
    m.jumpTo({ zoom: z });
  }, { passive: false });
  m.on("style.load", setupStyle);
  m.on("zoom", drawCar); // 확대·축소에 맞춰 차 크기도 바꾼다

  // 눌러서 사고 내용 보기
  m.on("click", "nav-acc-dot", (e) => {
    const a = e.features[0].properties;
    new maplibregl.Popup({ closeButton: true, offset: 10, className: "nav-pop" })
      .setLngLat(e.features[0].geometry.coordinates)
      .setHTML(`<b>${esc(a.date)} ${esc(a.time)}</b><br>${esc(a.road)} ${a.km}km · ${esc(a.cause) || "원인 미상"}<br>사망 ${a.dead} · 부상 ${a.injured}`)
      .addTo(m);
  });
  m.on("mouseenter", "nav-acc-dot", () => (m.getCanvas().style.cursor = "pointer"));
  m.on("mouseleave", "nav-acc-dot", () => (m.getCanvas().style.cursor = ""));
  // 지도를 한 번 누르면(사고 점이 아닌 곳) 화면 쪽에 알린다 — 모의 주행의 설정 상자 열기
  m.on("click", (e) => {
    if (m.getLayer("nav-acc-dot") && m.queryRenderedFeatures(e.point, { layers: ["nav-acc-dot"] }).length) return;
    if (typeof onNavTap === "function") onNavTap();
  });

  // 타일이 다 받아질 때('load')까지 기다리지 않고, 스타일이 준비되면(setupStyle가 레이어를 얹은 뒤) 바로 쓴다.
  // 'load'는 느린 망이나 첫 로딩 중 주간↔야간 전환 때 한참 늦거나 오지 않을 수 있다.
  nav.ready = new Promise((resolve) => m.once("style.load", () => resolve()));
  return nav.ready;
}

function setOverlayData() {
  const m = nav.map, d = nav.data;
  if (!m.getSource("nav-route")) return; // 스타일을 바꾸는 중이면 style.load에서 다시 얹는다
  m.getSource("nav-route").setData(d.route);
  m.getSource("nav-risk").setData(d.risk);
  m.getSource("nav-spots").setData(d.spots);
  m.getSource("nav-acc").setData(d.acc);
}

// 단속카메라 표지: 지도 글자 레이어 대신 HTML 표지(경로당 수십 개)로 그린다. 제한속도 표지 모양, 구간단속은 이름표.
function setCamMarkers(list) {
  (nav.camMarkers || []).forEach((mk) => mk.remove());
  nav.camMarkers = list.map(({ lonlat, label, sec }) => {
    const el = document.createElement("div");
    el.className = sec ? "nav-cam sec" : `nav-cam${label ? "" : " none"}`;
    el.textContent = label || "";
    el.setAttribute("aria-hidden", "true");
    return new maplibregl.Marker({ element: el, pitchAlignment: "viewport", rotationAlignment: "viewport" }).setLngLat(lonlat).addTo(nav.map);
  });
}

// 경로·위험 구간·사고 다발 지점을 주행 지도에 올리고 보여준다
async function navShow(p) {
  $("#nav").hidden = false;
  $("#map").style.visibility = "hidden";
  // 지금 시각·출발지의 해 위치로 주간/야간을 고른다 (처음 만들 때는 바로 그 스타일로)
  const night = wantNight(p.path[0]);
  nav.themeAt = Date.now();
  if (!nav.map) nav.night = night;
  await navInit();
  nav.map.resize();
  nav.heading = null;
  nav.userZoom = null;
  nav.data = {
    route: { type: "Feature", geometry: { type: "LineString", coordinates: p.path } },
    risk: {
      type: "FeatureCollection",
      features: (p.r.risk.available ? p.r.risk.segments : [])
        .filter((s) => s.grade >= 2)
        .map((s) => ({ type: "Feature", properties: { color: GRADE_COLOR[s.grade] }, geometry: { type: "LineString", coordinates: s.coords } })),
    },
    spots: {
      type: "FeatureCollection",
      features: p.spots.map((s) => ({
        type: "Feature",
        properties: { label: `사고 ${s.count}건` },
        geometry: { type: "Point", coordinates: pointAt(p.path, p.cum, s.at) },
      })),
    },
    acc: {
      type: "FeatureCollection",
      features: p.acc.map((a) => ({
        type: "Feature",
        properties: { date: a.date, time: a.time, road: a.road, km: a.km, cause: a.cause, dead: a.dead, injured: a.injured,
          label: `${a.cause || "사고"}${a.dead > 0 ? ` · 사망 ${a.dead}` : ""}` },
        geometry: { type: "Point", coordinates: [a.lon, a.lat] },
      })),
    },
  };
  setCamMarkers([
    ...(p.cams || []).map((c) => ({ lonlat: [c.lon, c.lat], label: c.limit ? String(c.limit) : "", sec: false })),
    ...(p.secs || []).flatMap((s) => [
      { lonlat: pointAt(p.path, p.cum, s.from), label: "구간단속 시작", sec: true },
      { lonlat: pointAt(p.path, p.cum, s.to), label: "구간단속 끝", sec: true },
    ]),
  ]);
  setOverlayData();
  nav.carAt = p.path[0];
  drawCar();
  if (night !== nav.night) setNight(night);
  else if (typeof showThemeNote === "function") showThemeNote();
}

function navHide() {
  $("#nav").hidden = true;
  $("#map").style.visibility = "";
  nav.carAt = null;
  drawCar();
}

function setNight(on) {
  nav.night = on;
  if (typeof showThemeNote === "function") showThemeNote();
  if (nav.map) nav.map.setStyle(NAV_STYLES[on ? "night" : "day"], { diff: false }); // style.load에서 레이어를 다시 얹는다
}

// 설정 상자에서 자동/주간/야간을 고른다
function navSetTheme(theme, lonlat) {
  nav.theme = theme;
  savePrefs();
  const on = wantNight(lonlat || nav.carAt || undefined);
  if (on !== nav.night) setNight(on);
}

// 경로 위 거리 along에서의 진행 방향(도, 북=0)
function bearingAt(p, along) {
  const a = pointAt(p.path, p.cum, Math.max(0, along - 20));
  const b = pointAt(p.path, p.cum, Math.min(p.total, along + 60));
  const rad = Math.PI / 180;
  const y = Math.sin((b[0] - a[0]) * rad) * Math.cos(b[1] * rad);
  const x = Math.cos(a[1] * rad) * Math.sin(b[1] * rad) - Math.sin(a[1] * rad) * Math.cos(b[1] * rad) * Math.cos((b[0] - a[0]) * rad);
  return (Math.atan2(y, x) / rad + 360) % 360;
}

// 차량 위치·방향·속도로 카메라를 맞춘다. 방향은 급히 돌지 않게 조금씩 따라간다.
function navUpdate(lonlat, heading, kmh, follow) {
  if (!nav.map) return;
  // 자동이면 1분마다 해 위치를 다시 본다 (주행 중 해가 지면 야간 지도로)
  if (nav.theme === "auto" && Date.now() - nav.themeAt > 60000) {
    nav.themeAt = Date.now();
    const on = wantNight(lonlat);
    if (on !== nav.night) setNight(on);
  }
  if (nav.heading == null) nav.heading = heading;
  else {
    const diff = ((heading - nav.heading + 540) % 360) - 180;
    nav.heading = (nav.heading + diff * 0.15 + 360) % 360;
  }
  nav.carAt = lonlat;
  if (!follow) return drawCar();
  // 차량을 화면 아래쪽(보이는 영역의 약 72% 높이)에 두어 앞쪽 길을 더 보여준다
  const h = nav.el.clientHeight;
  const panel = $("#sim");
  let panelTop = h;
  if (panel.classList.contains("drive")) panelTop = panel.getBoundingClientRect().top - nav.el.getBoundingClientRect().top;
  else if (panel.classList.contains("tm")) panelTop = h - ($(".tm-bar")?.offsetHeight || 0);
  const avail = Math.max(120, Math.min(h, panelTop));
  nav.map.jumpTo({
    center: lonlat,
    bearing: nav.three ? nav.heading : 0,
    pitch: nav.three ? 60 : 0,
    zoom: nav.userZoom ?? navZoomFor(kmh),
    padding: { top: nav.three ? avail * 0.44 : 0, bottom: h - avail, left: 0, right: 0 },
  });
  drawCar(); // 카메라 배율이 정해진 뒤에 그려야 화면 크기가 맞는다
}

function navToggle3D() {
  nav.three = !nav.three;
  return nav.three;
}
