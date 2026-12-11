// SafeRoute.AI 모의 주행·주행 안내 — 선택한 경로 위의 위치(가상 차량 또는 GPS)에 맞춰 위험 구간은 화면과 음성으로 안내하고,
// 사고 다발 지점은 화면 오른쪽 카드로 보여주고, 지점에 닿으면 최근 사고·사망자·원인별 주의 멘트를 읽는다.
// 비교 결과에 이미 들어 있는 데이터만 쓰므로 외부 API를 더 부르지 않는다.
const SIM = {
  ALERT_M: 1000, // 이 거리 앞에서 미리 알린다
  NEAR_M: 200, // 경로에서 이보다 먼 사고는 알림에서 뺀다
  CLUSTER_M: 1000, // 이 길이 안에 모인 사고를 한 지점으로 묶는다
  CLUSTER_MIN: 3, // 사고 다발 지점의 최소 건수
  CLUSTER_RATIO: 2, // 경로 평균(1km당 건수)의 이 배수 이상 모인 곳만 다발 지점으로 본다
  SPOT_GAP_M: 5000, // 다발 지점끼리 이보다 가까우면 건수가 많은 쪽만 알린다 (안내 피로 방지)
  ZONE_GAP_M: 300, // 심각·위험 구간 사이가 이보다 가까우면 한 구간으로 본다
};

const sim = { route: null, raf: 0, playing: false, pos: 0, last: 0 };

// ---------- 거리 계산 ----------
function hav(a, b) {
  const R = 6371000, rad = Math.PI / 180;
  const dLat = (b[1] - a[1]) * rad, dLon = (b[0] - a[0]) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * rad) * Math.cos(b[1] * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

// 점을 경로 위에 투영해 (경로 시작점부터의 거리, 경로까지 거리)를 구한다
function project(path, cum, p) {
  let best = { d: Infinity, along: 0 };
  const kx = Math.cos((p[1] * Math.PI) / 180) * 111320, ky = 110540;
  for (let i = 0; i < path.length - 1; i++) {
    const ax = (path[i][0] - p[0]) * kx, ay = (path[i][1] - p[1]) * ky;
    const bx = (path[i + 1][0] - p[0]) * kx, by = (path[i + 1][1] - p[1]) * ky;
    const dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy;
    const t = L2 ? Math.min(1, Math.max(0, -(ax * dx + ay * dy) / L2)) : 0;
    const d = Math.hypot(ax + t * dx, ay + t * dy);
    if (d < best.d) best = { d, along: cum[i] + t * (cum[i + 1] - cum[i]) };
  }
  return best;
}

function pointAt(path, cum, along) {
  let lo = 0, hi = cum.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (cum[mid] <= along) lo = mid; else hi = mid;
  }
  const t = cum[hi] > cum[lo] ? (along - cum[lo]) / (cum[hi] - cum[lo]) : 0;
  return [path[lo][0] + t * (path[hi][0] - path[lo][0]), path[lo][1] + t * (path[hi][1] - path[lo][1])];
}

// ---------- 안내 대상 미리 계산 ----------
function prepare(r) {
  const path = r.coords;
  const cum = [0];
  for (let i = 1; i < path.length; i++) cum.push(cum[i - 1] + hav(path[i - 1], path[i]));
  const total = cum[cum.length - 1];

  // 위험지수 구간 → 경로 위 [시작, 끝] 구간
  const segs = (r.risk.available ? r.risk.segments : [])
    .map((s) => {
      const a = project(path, cum, s.coords[0]).along, b = project(path, cum, s.coords[s.coords.length - 1]).along;
      return { from: Math.min(a, b), to: Math.max(a, b), grade: s.grade, value: s.max ?? s.value };
    })
    .filter((s) => s.to > s.from)
    .sort((a, b) => a.from - b.from);

  // 심각(3)·위험(4) 구간을 이어 붙여 안내 단위로 만든다
  const zones = [];
  for (const s of segs.filter((x) => x.grade >= 3)) {
    const z = zones[zones.length - 1];
    if (z && s.from - z.to <= SIM.ZONE_GAP_M) {
      z.to = Math.max(z.to, s.to);
      z.grade = Math.max(z.grade, s.grade);
      z.value = Math.max(z.value, s.value);
    } else zones.push({ from: s.from, to: s.to, grade: s.grade, value: s.value });
  }

  // 사고를 경로 위로 옮겨 1km 안에 모인 것끼리 묶는다
  const acc = (r.accidents.available ? r.accidents.points || [] : [])
    .map((a) => ({ ...a, ...project(path, cum, [a.lon, a.lat]) }))
    .filter((a) => a.d <= SIM.NEAR_M)
    .sort((a, b) => a.along - b.along);
  const clusters = [];
  for (const a of acc) {
    const c = clusters[clusters.length - 1];
    if (c && a.along - c.from <= SIM.CLUSTER_M) c.items.push(a);
    else clusters.push({ from: a.along, items: [a] });
  }
  // 사고가 기록된 구간의 1km당 평균 건수를 기준으로 상대적으로 많은 곳만 고른다
  const spanKm = acc.length > 1 ? Math.max(1, (acc[acc.length - 1].along - acc[0].along) / 1000) : 1;
  const minCount = Math.max(SIM.CLUSTER_MIN, Math.ceil((SIM.CLUSTER_RATIO * acc.length) / spanKm));
  const kept = [];
  clusters
    .map((c) => ({ at: c.from, to: c.items[c.items.length - 1].along, ...accSummary(c.items), said: false }))
    .filter((s) => s.count >= minCount)
    .sort((a, b) => b.count - a.count)
    .forEach((s) => { if (!kept.some((k) => Math.abs(k.at - s.at) < SIM.SPOT_GAP_M)) kept.push(s); });
  const spots = kept.sort((a, b) => a.at - b.at);
  // 위험 구간마다 그 안에서 난 사고를 모아 둔다 (진입할 때 최근 사고·사망자를 안내)
  // 사고 자료가 없는 고속도로 구간 (화면 경로 거리로 맞춘다)
  const gk = r.distanceM ? total / r.distanceM : 1;
  const gaps = (r.accidents?.available ? r.accidents.gaps || [] : []).map((g) => ({ ...g, from: g.fromM * gk, to: g.toM * gk, said: false }));
  zones.forEach((z) => {
    const inZone = acc.filter((a) => a.along >= z.from && a.along <= z.to);
    z.acc = inZone.length ? accSummary(inZone) : null;
  });

  // 도로교통공단 TAAS 다발지역·위험지역 (시내·일반도로). 300m 앞에서 한 번 알린다.
  const taas = (r.taas?.available ? r.taas.spots : []).map((s) => ({ ...s, at: s.along * gk, said: false }));
  // 고정식·구간 단속카메라 (경찰청 표준데이터). 서버가 진행 방향 카메라만 골라 둔다.
  const camData = r.cameras?.available ? r.cameras : { points: [], sections: [] };
  const cams = camData.points.map((c) => ({ ...c, at: c.at * gk, said: false }));
  const secs = camData.sections.map((s) => ({ ...s, from: s.from * gk, to: s.to * gk, state: 0 }));
  return { path, cum, total, segs, zones, spots, gaps, taas, acc, cams, secs, minCount, speed: r.distanceM / Math.max(r.timeSec, 1), r };
}

// ---------- 사고 이력 안내 ----------
// 사고이력 데이터의 '원인' 값별 읽는 이름과 주의 멘트 (데이터에 있는 값은 이 9가지)
const CAUSE = {
  주시태만: ["전방 주시 태만", "앞을 계속 보세요. 휴대폰과 내비게이션 조작은 멈추세요."],
  졸음: ["졸음운전", "졸리면 참지 말고 가까운 휴게소나 졸음쉼터에서 쉬어 가세요."],
  과속: ["과속", "제한 속도를 지키고 속도를 줄이세요."],
  안전거리미확보: ["안전거리 미확보", "앞차와의 거리를 충분히 넓히세요."],
  타이어파손: ["타이어 파손", "차가 흔들리면 급제동하지 말고 천천히 속도를 줄여 갓길로 피하세요."],
  제동장치: ["제동장치 결함", "내리막에서는 브레이크를 나눠 밟고 엔진 브레이크를 함께 쓰세요."],
  무단보행: ["보행자 사고", "도로 위 사람과 멈춘 차량에 주의하세요."],
  차량부품이탈: ["차량 부품 이탈", "낙하물에 주의하고 화물차 뒤를 바짝 따르지 마세요."],
  기타: ["기타 원인", "속도를 줄이고 주변을 잘 살피세요."],
};
const causeOf = (c) => CAUSE[(c || "").replace(/\s/g, "")] || CAUSE.기타;
const causeShort = (c) => (c || "기타").replace(/\s/g, "");

// 사고 묶음 요약: 건수, 사망자(명), 사망 사고(건), 부상자, 주원인, 가장 최근 사고
function accSummary(items) {
  const causes = {};
  items.forEach((a) => a.cause && (causes[a.cause] = (causes[a.cause] || 0) + 1));
  const ranked = Object.entries(causes).sort((x, y) => y[1] - x[1]).map((e) => e[0]);
  const recent = [...items].sort((a, b) => `${a.date || ""} ${a.time || ""}`.localeCompare(`${b.date || ""} ${b.time || ""}`)).pop();
  return {
    count: items.length,
    deaths: items.reduce((n, a) => n + (a.dead || 0), 0),
    dead: items.filter((a) => a.dead > 0).length,
    injured: items.reduce((n, a) => n + (a.injured || 0), 0),
    cause: ranked[0] || "",
    // 최근 사고 원인이 '기타'면 주의 멘트는 구간에서 가장 많은 다른 원인을 따른다
    tipCause: recent?.cause && recent.cause !== "기타" ? recent.cause : ranked.find((c) => c !== "기타") || recent?.cause || "",
    last: recent?.date || "",
    lastCause: recent?.cause || "",
  };
}

// 사고 안내 한 덩어리: [화면 한 줄, 음성 문장]
function accTalk(s) {
  const [y, mo] = (s.last || "").split("-");
  const when = y && mo ? `${y}년 ${+mo}월` : "";
  const name = causeOf(s.lastCause)[0];
  const code = name.charCodeAt(name.length - 1) - 0xac00;
  const was = code >= 0 && code % 28 ? "이었습니다" : "였습니다"; // 받침이 있으면 '이었습니다'
  const say = `${when ? `최근 사고는 ${when}, ${name}${was}. ` :`주요 사고 원인은 ${name}입니다. `}` +
    `사고 ${s.count}건, ${s.deaths ? `사망자 ${s.deaths}명입니다.` : "사망자는 없었습니다."} ${causeOf(s.tipCause)[1]}`;
  const show = `${when ? `최근 ${y}.${mo} ` : ""}${causeShort(s.lastCause)} · 사고 ${s.count}건 · 사망 ${s.deaths}명`;
  return [show, say];
}

// ---------- 음성 ----------
const canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

function speak(text) {
  if (!canSpeak || !$("#sim-voice")?.checked) return;
  voiceSay(text); // 목소리·빠르기·클라우드/기기 선택은 voice.js
}

const sayDist = (m) => (m >= 950 ? `${(Math.round(m / 100) / 10).toString()}킬로미터` : `${Math.max(100, Math.round(m / 100) * 100)}미터`);
const showDist = (m) => (m >= 1000 ? `${(m / 1000).toFixed(1)}km` : `${Math.round(m / 10) * 10}m`);

function alert_(text, spoken, level) {
  if (sim.mode === "sim") hudToast(text, level); // 모의 주행: TMAP처럼 화면 아래 알림 한 줄
  else {
    const log = $("#sim-log");
    const li = document.createElement("li");
    li.className = `lv${level}`;
    li.textContent = text;
    log.prepend(li);
    while (log.children.length > 4) log.lastChild.remove();
  }
  speak(spoken || text);
}

// ---------- 화면 ----------
// mode "sim": 가상 차량을 배속으로 움직인다. mode "gps": 휴대폰 GPS 위치를 경로에 붙여 같은 알림을 낸다.
const OFF_ROUTE_M = 150; // GPS 위치가 경로에서 이보다 멀면 이탈로 본다
const GPS_WEAK_M = 100; // 위치 정확도가 이보다 나쁘면(±m) 이탈 판단을 보류한다(빌딩 사이·터널 출구의 튀는 위치로 새 경로를 찾지 않게)
const ARRIVE_M = 150; // 도착 판정
const JUMP_M = 2000; // 한 번에 이보다 크게 움직이면 지나친 지점은 알리지 않는다
// 경로 이탈 후 새 경로: 잠깐 벗어난 것(휴게소 진입 등)은 기다리고, 위험지수 API 호출이 늘지 않게 횟수를 묶는다
const TAAS_AHEAD_M = 300; // 시내 사고다발지역은 시내 속도에 맞춰 300m 앞에서 알린다
const REROUTE_AFTER_MS = 30000; // 이만큼 계속 벗어나 있으면 새 경로를 찾는다
const REROUTE_GAP_MS = 60000; // 새 경로 찾기 사이 최소 간격
const REROUTE_MAX = 5; // 한 번 주행에서 최대 횟수

function simOpen(r, mode = "sim") {
  simStop();
  const p = prepare(r);
  sim.route = p;
  sim.mode = mode;
  sim.pos = 0;
  sim.zoneState = p.zones.map(() => 0); // 0 아직, 1 미리 알림, 2 진입, 3 벗어남
  sim.started = false;
  sim.off = false;
  sim.fix = null;
  sim.offSince = 0;
  sim.rerouting = false;
  sim.reroutes = 0;
  sim.lastReroute = 0;

  if (mode === "sim") {
    // 모의 주행은 TMAP 모의주행 형태의 전체 화면(simhud.js)
    hudOpen(p);
    navShow(p).then(() => sim.route === p && update(false));
    return;
  }

  const gps = mode === "gps";
  const highKm = p.zones.reduce((a, z) => a + (z.to - z.from), 0) / 1000;
  const box = $("#sim");
  box.hidden = false;
  box.className = gps ? "sim drive" : "sim";
  document.body.classList.toggle("driving", gps);
  map.resize();
  box.innerHTML = `
    <div class="sim-head"><b>${gps ? "주행 안내" : "모의 주행"}</b>
      <span>${gps ? "화면을 보지 말고 음성으로 들으세요 · 길안내는 내비게이션 앱으로" : "실제 내비게이션 아님 · 운전 중 사용 금지"}</span>
      <button id="sim-close" class="sim-x" aria-label="끝내기">✕</button></div>
    <div class="sim-ctl">
      <button id="sim-play" class="primary">${gps ? "● 주행 시작" : "▶ 시작"}</button>
      ${gps ? "" : `<label>배속 <select id="sim-speed">
        <option value="1">실제 속도</option><option value="5">×5</option><option value="10" selected>×10</option><option value="20">×20</option><option value="30">×30</option><option value="60">×60</option>
      </select></label>`}
      <label class="sim-chk"><input type="checkbox" id="sim-voice" ${canSpeak ? "checked" : "disabled"}> 음성 안내</label>
      ${canSpeak ? `<button type="button" class="voice-open sim-voice-btn">목소리</button>` : ""}
      <label class="sim-chk"><input type="checkbox" id="sim-follow" checked> 따라가기</label>
      <button id="sim-3d" type="button" class="sim-3d" aria-pressed="${nav.three}">${nav.three ? "3D" : "2D"}</button>
    </div>
    ${gps ? `<div id="sim-gps" class="sim-gps">시작을 누르면 위치 권한을 묻습니다.</div>`
          : `<input id="sim-range" type="range" min="0" max="${Math.round(p.total)}" value="0" step="10" aria-label="주행 위치">`}
    <div class="sim-now">
      <div><span class="k">${gps ? "현재 속도" : "경과"}</span><b id="sim-clock">${gps ? "-" : "0분"}</b></div>
      <div><span class="k">남은 거리</span><b id="sim-left">${showDist(p.total)}</b></div>
      <div><span class="k">현재 구간</span><b id="sim-grade">-</b></div>
    </div>
    <div id="sim-next" class="sim-next"></div>
    ${gps ? `<div id="sim-reroute" class="sim-reroute" hidden></div>` : ""}
    <ul id="sim-log" class="sim-log"></ul>
    <p class="sim-foot">위험 구간 ${p.zones.length}곳(${highKm.toFixed(1)}km) · 사고 다발 지점 ${p.spots.length}곳(1km 안 ${p.minCount}건 이상)${canSpeak ? "" : " · 이 브라우저는 음성 안내를 지원하지 않습니다"}${
      r.risk.available ? "" : " · 위험지수가 없어 사고 지점만 안내합니다"
    }</p>`;

  $("#sim-close").onclick = simClose;
  $("#sim-play").onclick = gps ? () => (sim.watch != null ? simClose() : gpsStart()) : () => (sim.playing ? simPause() : simPlay());
  if (!gps) $("#sim-range").oninput = (e) => seek(+e.target.value);
  $("#sim-voice").onchange = (e) => { if (!e.target.checked) voiceStop(); };

  $("#sim-3d").onclick = (e) => {
    const on = navToggle3D();
    e.target.textContent = on ? "3D" : "2D";
    e.target.setAttribute("aria-pressed", on);
    update(false);
  };

  // 주행 중에는 3D 주행 지도(navview.js)로 바꿔 보여준다
  navShow(p).then(() => sim.route === p && update(false));
}

function announceStart(prefix) {
  const p = sim.route;
  const hk = p.zones.reduce((a, z) => a + (z.to - z.from), 0) / 1000;
  const left = p.total - sim.pos;
  const msg = `${prefix} 남은 거리 ${(left / 1000).toFixed(0)}킬로미터입니다.` +
    (p.r.risk.available ? ` 심각 이상 위험 구간은 ${p.zones.length}곳, ${hk.toFixed(0)}킬로미터입니다.` : "");
  alert_(`출발 · 남은 ${showDist(left)}, 위험 구간 ${p.zones.length}곳`, msg, 1);
}

// ---------- 모의 주행 ----------
function simPlay() {
  if (!sim.route) return;
  if (sim.pos >= sim.route.total) seek(0);
  if (sim.pos === 0) announceStart(`모의 주행을 시작합니다. 예상 ${fmtMin(sim.route.r.timeSec)},`);
  sim.playing = true;
  sim.last = performance.now();
  setPlayButton("⏸", "일시정지");
  sim.raf = requestAnimationFrame(tick);
}

function simPause() {
  sim.playing = false;
  cancelAnimationFrame(sim.raf);
  if (sim.mode === "sim" && sim.route) {
    setPlayButton("▶", "계속");
    update(false); // 멈추면 속도 표시를 0으로
  }
}

function setPlayButton(icon, label) {
  const b = $("#sim-play");
  if (!b) return;
  b.textContent = icon;
  b.setAttribute("aria-label", label);
}

function tick(now) {
  if (!sim.playing) return;
  const p = sim.route;
  const dt = Math.min(0.25, (now - sim.last) / 1000);
  sim.last = now;
  // 도로 구간마다 TMAP 예상 속도로 달린다 (고속도로는 빠르게, 시내는 느리게)
  sim.pos = Math.min(p.total, sim.pos + (dt * speedAt(p, sim.pos) * sim.mult) / 3.6);
  checkAlerts();
  update(true);
  if (sim.pos >= p.total) {
    simPause();
    setPlayButton("↻", "처음부터 다시");
    alert_("도착 · 모의 주행을 마쳤습니다", "목적지에 도착했습니다. 모의 주행을 마칩니다.", 1);
    return;
  }
  sim.raf = requestAnimationFrame(tick);
}

// ---------- GPS 주행 ----------
function gpsStart() {
  const msg = $("#sim-gps");
  if (!window.isSecureContext) {
    msg.innerHTML = `<b>HTTPS 주소에서만 위치를 쓸 수 있습니다.</b> 휴대폰에서는 README의 "휴대폰에서 쓰기" 주소(https://…:8443)로 접속하세요.`;
    return;
  }
  if (!("geolocation" in navigator)) {
    msg.textContent = "이 브라우저는 위치 기능을 지원하지 않습니다.";
    return;
  }
  // 음성은 사용자가 누른 순간에 한 번 말해야 모바일에서 이후 안내가 나온다
  speak("주행 안내를 준비합니다.");
  msg.textContent = "위치를 찾는 중…";
  $("#sim-play").textContent = "■ 주행 종료";
  keepAwake(true);
  sim.watch = navigator.geolocation.watchPosition(onFix, onFixError, { enableHighAccuracy: true, maximumAge: 1000, timeout: 20000 });
}

function onFixError(e) {
  const why = { 1: "위치 권한이 거부되었습니다. 브라우저 설정에서 이 사이트의 위치 권한을 허용해 주세요.", 2: "위치를 찾을 수 없습니다.", 3: "위치 응답이 늦습니다. 계속 시도합니다." }[e.code] || e.message;
  $("#sim-gps").textContent = why;
}

// 직전 위치 근처부터 찾아 같은 곳을 두 번 지나는 경로에서도 앞뒤가 뒤바뀌지 않게 한다
function locate(p, lonlat) {
  if (sim.started) {
    const lo = sim.pos - 1000, hi = sim.pos + 5000;
    let a = 0, b = p.path.length - 1;
    while (a < b && p.cum[a + 1] < lo) a++;
    while (b > a && p.cum[b - 1] > hi) b--;
    const near = project(p.path.slice(a, b + 1), p.cum.slice(a, b + 1), lonlat);
    if (near.d <= OFF_ROUTE_M) return near;
  }
  return project(p.path, p.cum, lonlat);
}

function onFix(f) {
  const p = sim.route;
  if (!p || sim.mode !== "gps") return;
  const c = f.coords, lonlat = [c.longitude, c.latitude];
  const hit = locate(p, lonlat);
  const prev = sim.fix;
  sim.fix = { t: f.timestamp, lonlat };
  let kmh = c.speed != null && c.speed >= 0 ? c.speed * 3.6 : null;
  if (kmh == null && prev && f.timestamp > prev.t && f.timestamp - prev.t <= 30000) kmh = (hav(prev.lonlat, lonlat) / ((f.timestamp - prev.t) / 1000)) * 3.6;
  if (kmh != null && kmh > 250) kmh = null; // 신호가 끊겼다 잡힌 직후의 튀는 값은 버린다
  $("#sim-clock").textContent = kmh == null ? "-" : `${Math.round(kmh)}km/h`;
  $("#sim-gps").innerHTML = `GPS 정확도 ±${Math.round(c.accuracy)}m${c.accuracy > 100 ? " · <b>신호 약함</b>" : ""} · 경로까지 ${Math.round(hit.d)}m`;

  const follow = $("#sim-follow").checked;
  const weak = !(c.accuracy <= GPS_WEAK_M); // 정확도 값이 없어도 약한 신호로 본다
  if (hit.d > OFF_ROUTE_M && weak) {
    // 신호가 약할 때는 이탈로 단정하지 않는다: 알림·새 경로 찾기·이탈 시각 모두 그대로 두고 위치만 보여 준다.
    // (이미 이탈 중이면 이탈 시각을 지우지 않아, 신호가 돌아온 뒤 실제 이탈은 곧바로 이어서 판단한다)
    if (sim.started) $("#sim-gps").innerHTML += " · 이탈 판단 보류";
    navUpdate(lonlat, c.heading != null && !Number.isNaN(c.heading) ? c.heading : nav.heading ?? 0, kmh, follow);
    return;
  }
  if (hit.d > OFF_ROUTE_M) {
    if (!sim.off && sim.started) {
      alert_("경로를 벗어났습니다", "선택한 경로를 벗어났습니다. 계속 벗어나 있으면 새 경로를 찾습니다.", 2);
      sim.offSince = f.timestamp;
    }
    sim.off = true;
    if (sim.started && f.timestamp - sim.offSince >= REROUTE_AFTER_MS) reroute(lonlat, f.timestamp);
    if (!sim.started) $("#sim-gps").innerHTML += ` · <b>출발 경로 위에 있지 않습니다.</b> 경로에 들어서면 안내를 시작합니다.`;
    // 경로 밖에서는 기기가 알려주는 진행 방향을 쓴다
    navUpdate(lonlat, c.heading != null && !Number.isNaN(c.heading) ? c.heading : nav.heading ?? 0, kmh, follow);
    return;
  }
  if (sim.off && sim.started) alert_("경로로 돌아왔습니다", "경로로 돌아왔습니다. 안내를 이어갑니다.", 1);
  sim.off = false;
  if (!sim.started) {
    sim.started = true;
    seek(hit.along); // 출발점이 아니어도 지나온 지점은 알리지 않는다
    announceStart("주행 안내를 시작합니다.");
  } else if (Math.abs(hit.along - sim.pos) > JUMP_M) {
    seek(hit.along); // 터널 등으로 신호가 끊겼다 잡히면 그 사이 지점을 몰아서 알리지 않는다
  } else {
    sim.pos = hit.along;
  }
  checkAlerts();
  update(false);
  navUpdate(lonlat, bearingAt(p, sim.pos), kmh, follow);
  if (p.total - sim.pos <= ARRIVE_M) {
    alert_("도착 · 주행 안내를 마쳤습니다", "목적지 부근입니다. 주행 안내를 마칩니다.", 1);
    gpsStop();
    $("#sim-play").textContent = "● 다시 시작";
  }
}

// 경로를 계속 벗어나 있으면 지금 위치에서 도착지까지 TMAP 추천 경로 1개를 받아 안내를 바꾼다.
// 운전 중에는 후보를 고르게 하지 않는다. 바뀐 경로의 위험 요약은 음성 한 문장으로만 알리고, 자세한 내용은 정차 후 화면에서 본다.
async function reroute(lonlat, now) {
  if (sim.rerouting || sim.reroutes >= REROUTE_MAX || now - sim.lastReroute < REROUTE_GAP_MS || !state.body) return;
  sim.rerouting = true;
  sim.lastReroute = now;
  sim.reroutes++;
  const box = $("#sim-reroute");
  box.hidden = false;
  box.textContent = "경로를 벗어나 지금 위치에서 새 경로를 찾는 중입니다…";
  speak("지금 위치에서 새 경로를 찾습니다.");
  const old = sim.route;
  const req = JSON.parse(state.body);
  const body = JSON.stringify({ ...req, start: { name: "주행 중 현재 위치", lat: lonlat[1], lon: lonlat[0] }, single: true });
  const post = (path) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body });
  try {
    const res = await post("/api/compare");
    const r = res.routes[0];
    if (r.risk.pending) {
      try {
        const rk = (await post("/api/risk")).routes[0];
        Object.assign(r, { risk: rk.risk, reason: rk.reason });
      } catch (e) {
        r.risk = { available: false, reason: e.message };
      }
    }
    // 기다리는 사이 원래 경로로 돌아왔거나 주행을 끝냈으면 버린다
    if (sim.route !== old || sim.watch == null || !sim.off) {
      box.hidden = true;
      return;
    }
    switchRoute(r);
  } catch (e) {
    box.textContent = `새 경로를 받지 못했습니다: ${e.message}. 원래 경로로 돌아오면 안내를 이어갑니다.`;
  } finally {
    sim.rerouting = false;
  }
}

function switchRoute(r) {
  const p = prepare(r);
  sim.route = p;
  sim.pos = 0;
  sim.zoneState = p.zones.map(() => 0);
  sim.off = false; // 다음 위치부터 새 경로 기준으로 판정 ('경로로 돌아왔습니다'를 말하지 않게)
  sim.offSince = 0;
  const hk = p.zones.reduce((a, z) => a + (z.to - z.from), 0) / 1000;
  const acc = r.accidents?.available ? `사고 이력 ${r.accidents.total}건, 사망자 ${r.accidents.dead}명` : "사고 이력 확인 불가";
  const risk = r.risk.available ? `심각 이상 위험 구간 ${p.zones.length}곳(${hk.toFixed(1)}km)` : "위험지수 확인 불가";
  $("#sim-reroute").innerHTML =
    `<b>새 경로로 안내 중</b> (${new Date().toLocaleTimeString("ko-KR", { hour: "numeric", minute: "2-digit" })}, TMAP 추천) · ${fmtMin(r.timeSec)} · ${fmtKm(r.distanceM)} · ${risk} · ${acc}<br>` +
    `<small>운전 중에는 확인하지 마세요. 자세한 근거는 정차한 뒤 주행을 끝내고 경로 비교를 다시 하면 볼 수 있습니다.</small>`;
  $("#sim-left").textContent = showDist(p.total);
  navShow(p).then(() => sim.route === p && update(false));
  const say = `새 경로로 안내합니다. 남은 거리 ${(p.total / 1000).toFixed(0)}킬로미터입니다.` +
    (r.risk.available ? ` 심각 이상 위험 구간은 ${p.zones.length}곳, ${hk.toFixed(0)}킬로미터입니다.` : " 위험지수를 받지 못해 사고 지점만 안내합니다.");
  alert_(`새 경로 · 남은 ${showDist(p.total)}, 위험 구간 ${p.zones.length}곳`, say, 1);
}

function gpsStop() {
  if (sim.watch != null) navigator.geolocation.clearWatch(sim.watch);
  sim.watch = null;
  keepAwake(false);
}

// 주행 중 화면이 꺼지면 위치와 음성이 멈추므로 화면을 켜 둔다 (지원하는 브라우저만)
async function keepAwake(on) {
  try {
    if (on && "wakeLock" in navigator) sim.lock = await navigator.wakeLock.request("screen");
    else if (!on && sim.lock) { await sim.lock.release(); sim.lock = null; }
  } catch { /* 배터리 절약 모드 등에서는 거부될 수 있다 */ }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && sim.watch != null) keepAwake(true);
});

// ---------- 공통 ----------
function simStop() {
  simPause();
  gpsStop();
  voiceStop();
  navHide();
  $("#acc-card").hidden = true;
  sim.route = null;
}

function simClose() {
  simStop();
  $("#sim").hidden = true;
  $("#sim").className = "sim";
  document.body.classList.remove("driving");
  if (state.result) drawMap(); // drawMap이 지도 크기를 다시 잰다
}

function seek(pos) {
  const p = sim.route;
  sim.pos = Math.max(0, Math.min(p.total, pos));
  // 이미 지난 구간은 알리지 않고, 앞에 있는 지점은 다음 checkAlerts에서 알린다
  p.zones.forEach((z, i) => (sim.zoneState[i] = z.to < sim.pos ? 3 : z.from <= sim.pos ? 2 : 0));
  p.spots.forEach((s) => (s.said = s.at < sim.pos));
  p.gaps.forEach((g) => (g.said = g.from < sim.pos - 500));
  p.taas.forEach((s) => (s.said = s.at < sim.pos));
  p.cams.forEach((c) => (c.said = c.at < sim.pos));
  p.secs.forEach((s) => (s.state = s.to <= sim.pos ? 3 : s.from <= sim.pos ? 2 : 0));
  if (sim.mode === "sim") hudSeek(p);
  nav.heading = null; // 다른 자리로 옮기면 지도 방향을 천천히 돌리지 않고 바로 맞춘다
  update(true);
}

function checkAlerts() {
  const p = sim.route, pos = sim.pos;
  p.zones.forEach((z, i) => {
    const st = sim.zoneState[i], len = z.to - z.from, label = GRADE[z.grade];
    if (st < 1 && pos >= z.from - SIM.ALERT_M && pos < z.from) {
      sim.zoneState[i] = 1;
      alert_(
        `${showDist(z.from - pos)} 앞 ${label} 구간 · ${showDist(len)} · 최고 지수 ${z.value}`,
        `${sayDist(z.from - pos)} 앞, ${label} 구간이 ${sayDist(len)} 이어집니다. 속도를 줄이고 차간 거리를 넓히세요.`,
        z.grade
      );
    } else if (st < 2 && pos >= z.from && pos < z.to) {
      sim.zoneState[i] = 2;
      // 구간 안에 사고 이력이 있으면 진입할 때 최근 사고·사망자와 원인별 주의 멘트를 덧붙인다
      if (z.acc) {
        const [show, say] = accTalk(z.acc);
        alert_(`${label} 구간 진입 · ${show}`, `${label} 구간에 들어왔습니다. ${st === 0 ? `${sayDist(len)} 이어집니다. ` : ""}${say}`, z.grade);
      } else if (st === 0) alert_(`${label} 구간 진입 · ${showDist(len)}`, `${label} 구간에 들어왔습니다. ${sayDist(len)} 이어집니다.`, z.grade);
    } else if (st === 2 && pos >= z.to) {
      sim.zoneState[i] = 3;
      if (len >= 2000) alert_("위험 구간을 벗어났습니다", null, 1);
    }
  });
  // TAAS 시내 사고다발지역: 300m 앞에서 한 번
  for (const s of p.taas) {
    if (s.said || s.at - pos > TAAS_AHEAD_M || pos > s.at + 50) continue;
    s.said = true;
    const [show, say] = taasTalk(s, Math.max(0, s.at - pos));
    alert_(show, say, s.dead ? 4 : 3);
  }
  camAlerts(p, pos);
  // 사고 자료가 없는 구간에 들어서면 한 번 알린다 (사고 안내가 없는 이유를 운전자가 알 수 있게)
  for (const g of p.gaps) {
    if (g.said || pos < g.from || pos > g.to) continue;
    g.said = true;
    alert_(`사고 자료 없는 구간 · ${g.name} ${g.km}km`, `여기서부터 약 ${Math.round(g.km)}킬로미터는 사고 기록이 없는 구간입니다. 공단 위험지수로만 안내합니다.`, 2);
  }
  // 사고 다발 지점에 닿으면 음성으로도 알린다. 사고 안내를 이미 한 위험 구간 안이면 되풀이하지 않는다.
  for (const s of p.spots) {
    if (s.said || pos < s.at || pos > Math.max(s.to, s.at) + 50) continue;
    s.said = true;
    if (p.zones.some((z) => z.acc && z.from <= s.at && s.at <= z.to)) continue;
    const [show, say] = accTalk(s);
    alert_(`사고다발 지점 · ${show}`, `사고 다발 지점입니다. ${say}`, s.deaths ? 4 : 3);
  }
}

function update(move) {
  const p = sim.route;
  if (!p) return;
  accCard(p, sim.pos);
  if (sim.mode === "sim") return hudUpdate(p);
  $("#sim-left").textContent = showDist(p.total - sim.pos);

  const seg = p.segs.find((s) => s.from <= sim.pos && sim.pos <= s.to);
  $("#sim-grade").innerHTML = seg
    ? `<span class="grade g${seg.grade}">${GRADE[seg.grade]}</span> ${seg.value}`
    : `<span class="grade na">${p.r.risk.available ? "자료 없음" : "확인 불가"}</span>`;

  const z = p.zones.find((x) => x.to > sim.pos);
  const parts = [];
  const cam = camStatus(p, sim.pos);
  if (cam) parts.push(cam.section && cam.left != null ? `<b>구간단속 중</b> · ${showDist(cam.left)} 남음${cam.limit ? ` · 제한 ${cam.limit}km/h` : ""}`
    : `${cam.section ? "구간단속" : `${CAM_NAME[cam.kind]} 단속`} <b>${showDist(cam.ahead)}</b> 앞${cam.limit ? ` · 제한 ${cam.limit}km/h` : ""}`);
  if (z) parts.push(z.from <= sim.pos ? `<b class="t${z.grade}">${GRADE[z.grade]} 구간 주행 중</b> · ${showDist(z.to - sim.pos)} 남음` : `다음 위험 구간 <b>${showDist(z.from - sim.pos)}</b> 앞 · ${showDist(z.to - z.from)}`);
  $("#sim-next").innerHTML = parts.join("<br>") || "남은 경로에 안내할 지점이 없습니다.";
}

// ---------- 단속카메라 ----------
const CAM_NAME = { speed: "과속", signal: "신호", both: "신호·과속" };
const camAhead = (c) => (c.limit >= 80 ? 600 : 300); // 고속 도로는 600m, 시내는 300m 앞에서

function camAlerts(p, pos) {
  for (const c of p.cams) {
    if (c.said || c.at - pos > camAhead(c)) continue;
    c.said = true;
    const ahead = c.at - pos;
    if (ahead < 30) continue; // 위치를 옮겨 바로 앞에 놓였으면 늦은 안내는 하지 않는다
    alert_(
      `${showDist(ahead)} 앞 ${CAM_NAME[c.kind]} 단속${c.limit ? ` · 제한 ${c.limit}km/h` : ""}`,
      `${sayDist(ahead)} 앞 ${CAM_NAME[c.kind].replace("·", " ")} 단속 카메라가 있습니다.${c.limit ? ` 제한속도 ${c.limit}킬로미터.` : ""}`,
      2
    );
  }
  for (const s of p.secs) {
    const len = s.to - s.from, lim = s.limit ? ` 제한속도 ${s.limit}킬로미터.` : "";
    if (s.state < 1 && pos >= s.from - 600 && pos < s.from) {
      s.state = 1;
      alert_(`${showDist(s.from - pos)} 앞 구간단속 시작 · ${showDist(len)}${s.limit ? ` · 제한 ${s.limit}km/h` : ""}`,
        `${sayDist(s.from - pos)} 앞부터 ${sayDist(len)} 구간단속입니다.${lim}`, 2);
    } else if (s.state < 2 && pos >= s.from && pos < s.to) {
      s.state = 2;
      if (pos - s.from < 300) alert_(`구간단속 시작 · ${showDist(len)}`, `구간단속이 시작됩니다. 평균 속도를 지키세요.${lim}`, 2);
    } else if (s.state < 3 && pos >= s.to) {
      s.state = 3;
      alert_("구간단속 종료", "구간단속이 끝났습니다.", 1);
    }
  }
}

// 화면에 띄울 단속 정보: 구간단속 안이면 남은 거리, 아니면 1km 안의 다음 카메라
function camStatus(p, pos) {
  const sec = p.secs.find((s) => s.from <= pos && pos < s.to);
  if (sec) return { section: true, limit: sec.limit, left: sec.to - pos };
  const c = p.cams.find((x) => x.at >= pos - 20 && x.at - pos <= 1000);
  if (c) return { section: false, limit: c.limit, ahead: Math.max(0, c.at - pos), kind: c.kind };
  const next = p.secs.find((s) => s.from > pos && s.from - pos <= 1000);
  return next ? { section: true, limit: next.limit, ahead: next.from - pos, len: next.to - next.from } : null;
}

// 사고 다발 지점 카드: 1km 앞부터 지점을 다 지날 때까지 오른쪽에 띄운다 (음성은 checkAlerts에서 지점에 닿을 때)
function accCard(p, pos) {
  const card = $("#acc-card");
  const side = $("#tm-side");
  const s = p.spots.find((x) => pos <= Math.max(x.to, x.at) + 50 && x.at - pos <= SIM.ALERT_M);
  if (!s || (side && !side.hidden)) return (card.hidden = true);
  const ahead = s.at - pos;
  card.className = `acc-card${s.dead ? " dead" : ""}`;
  card.innerHTML = `
    <div class="acc-head"><span class="tm-tri">!</span><b>사고다발 지점</b></div>
    <div class="acc-dist">${ahead > 0 ? `${showDist(ahead)} 앞` : "통과 중"}</div>
    <dl>
      <dt>사고</dt><dd>${s.count}건${s.to - s.at >= 100 ? ` · ${showDist(s.to - s.at)} 구간` : ""}</dd>
      ${s.dead ? `<dt>사망 사고</dt><dd class="dead">${s.dead}건 · 사망자 ${s.deaths}명</dd>` : ""}
      ${s.injured ? `<dt>부상자</dt><dd>${s.injured}명</dd>` : ""}
      ${s.cause ? `<dt>주원인</dt><dd>${s.cause}</dd>` : ""}
      ${s.last ? `<dt>최근</dt><dd>${s.last}</dd>` : ""}
    </dl>`;
  card.hidden = false;
}
