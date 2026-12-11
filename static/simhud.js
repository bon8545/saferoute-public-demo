// SafeRoute.AI 모의 주행 화면 — TMAP 3D 모의주행처럼 전체 화면 지도 위에 회전 안내판·현재 속도·남은 거리·도착 시각을 얹는다.
// 화면을 한 번 누르면 오른쪽에 배속·위치 이동·보기·차량 설정 상자가 열린다 (TMAP 모의주행과 같은 조작).
// 회전 안내는 TMAP 경로 응답의 안내점(turnType·설명)을 그대로 쓴다.

const SIM_SPEEDS = [1, 2, 4, 10, 20, 40]; // 실제 속도 대비 배속
const HUD = { toastTimer: 0 };

// ---------- 회전 안내 ----------
// TMAP turnType → [아이콘, 음성 문구]
function turnInfo(code) {
  if (code === 12) return ["left", "좌회전"];
  if (code === 13) return ["right", "우회전"];
  if (code === 14 || code === 15) return ["uturn", "유턴"];
  if (code === 16 || code === 17) return ["slight-left", `${code === 16 ? 8 : 10}시 방향 좌회전`];
  if (code === 18 || code === 19) return ["slight-right", `${code === 18 ? 2 : 4}시 방향 우회전`];
  if (code === 43 || code === 117) return ["slight-right", "오른쪽 방향"];
  if (code === 44 || code === 118) return ["slight-left", "왼쪽 방향"];
  if (code === 101 || code === 111) return ["slight-right", "오른쪽 고속도로 입구"];
  if (code === 102 || code === 112) return ["slight-left", "왼쪽 고속도로 입구"];
  if (code === 103 || code === 113) return ["straight", "고속도로 입구"];
  if (code === 104 || code === 114) return ["slight-right", "오른쪽 출구"];
  if (code === 105 || code === 115) return ["slight-left", "왼쪽 출구"];
  if (code === 106 || code === 116) return ["straight", "출구"];
  if (code === 119) return ["straight", "지하차도"];
  if (code === 120) return ["straight", "고가도로"];
  if (code === 121) return ["straight", "터널"];
  if (code === 122) return ["straight", "교량"];
  if (code === 123) return ["straight", "지하차도 옆길"];
  if (code === 124) return ["straight", "고가도로 옆길"];
  if (code >= 131 && code <= 142) return ["rotary", `회전교차로 ${code - 130}시 방향`];
  if (code === 150) return ["rest", "졸음쉼터"];
  if (code === 151) return ["rest", "휴게소"];
  if (code >= 180 && code <= 189) return ["toll", "톨게이트"];
  if (code === 201) return ["dest", "목적지"];
  return ["straight", "직진"];
}

const TURN_ICONS = {
  straight: `<path d="M24 42V8M13 19l11-11 11 11"/>`,
  right: `<path d="M15 42V25a7 7 0 0 1 7-7h17M31 10l8 8-8 8"/>`,
  left: `<path d="M33 42V25a7 7 0 0 0-7-7H9M17 10l-8 8 8 8"/>`,
  "slight-right": `<path d="M18 42V29l14-17M22 12h10v10"/>`,
  "slight-left": `<path d="M30 42V29L16 12M26 12H16v10"/>`,
  uturn: `<path d="M31 42V19a8 8 0 0 0-16 0v13M8 25l7 7 7-7"/>`,
  rotary: `<circle cx="24" cy="23" r="7"/><path d="M24 42V30M24 16V6M18 12l6-6 6 6"/>`,
  dest: `<path d="M15 43V7M15 8h20l-5 7 5 7H15"/>`,
  rest: `<path d="M11 19h20v9a8 8 0 0 1-8 8h-4a8 8 0 0 1-8-8zM31 22h4a4 4 0 0 1 0 8h-4M15 8v6M21 8v6M27 8v6"/>`,
  toll: `<path d="M8 40V18h32v22M8 18l4-8h24l4 8M18 40V28h12v12"/>`,
};
const turnSvg = (kind, size = 48) => `<svg viewBox="0 0 48 48" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${TURN_ICONS[kind] || TURN_ICONS.straight}</svg>`;

// 고속도로 출입·분기는 1km 앞, 그 밖은 300m 앞에서 알린다
const turnAhead = (t) => ((t.turn >= 101 && t.turn <= 116) || t.turn === 151 || t.turn === 150 ? 1000 : 300);

// ---------- 속도·시간 ----------
function prepareHud(p) {
  const r = p.r;
  // 서버가 원본 경로 거리로 매긴 속도표를 화면 경로 길이에 맞춘다
  const scale = r.distanceM ? p.total / r.distanceM : 1;
  p.prof = (r.profile || []).map(([a, k]) => [a * scale, k]);
  const all = (r.turns || [])
    .map((t) => {
      const [icon, phrase] = turnInfo(t.turn);
      return { ...t, icon, phrase, at: project(p.path, p.cum, [t.lon, t.lat]).along, said: false };
    })
    .filter((t) => t.at > 1)
    .sort((a, b) => a.at - b.at);
  // 졸음쉼터·휴게소는 회전 안내판이 아니라 따로 알린다 (사고 원인 1·2위가 주시태만·졸음이라 쉬어 갈 곳을 알려 준다)
  p.turns = all.filter((t) => t.icon !== "rest");
  // 쉴 곳: 졸음쉼터(TMAP 안내점) + 휴게소(경로 상세에서 받아 둔 TMAP 장소검색 결과). 휴식 계획의 권장 지점은 표시해 둔다.
  const plan = typeof restPlan === "function" ? restPlan(r) : { stops: [] };
  p.rests = plan.stops.map((s) => ({ text: s.name, phrase: s.kind, at: s.at * (p.total / timeline(r).total), pick: s.pick, said: false }));
}

function speedAt(p, pos) {
  const prof = p.prof;
  if (!prof || !prof.length) return p.speed * 3.6;
  let lo = 0, hi = prof.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (prof[mid][0] <= pos) lo = mid; else hi = mid - 1;
  }
  return Math.max(15, prof[lo][1] || p.speed * 3.6);
}

const fmtClock = (d) => d.toLocaleTimeString("ko-KR", { hour: "numeric", minute: "2-digit" });

// ---------- 화면 ----------
function hudOpen(p) {
  prepareHud(p);
  sim.mult = sim.mult || 10;
  const box = $("#sim");
  box.hidden = false;
  box.className = "sim tm";
  document.body.classList.add("driving");
  map.resize();
  const highKm = p.zones.reduce((a, z) => a + (z.to - z.from), 0) / 1000;
  box.innerHTML = `
    <div class="tm-banner" id="tm-banner"><span class="tm-icon" id="tm-icon"></span>
      <div class="tm-what"><b id="tm-dist"></b><span id="tm-text"></span></div></div>
    <div class="tm-then" id="tm-then" hidden></div>
    <div class="tm-warn" id="tm-warn" hidden></div>
    <div class="tm-cam" id="tm-cam" hidden></div>
    <div class="tm-speed" aria-label="현재 속도"><b id="tm-speed">0</b></div>
    <div class="tm-grade" id="sim-grade"></div>
    <div class="tm-toast" id="tm-toast" role="status" hidden></div>
    <aside class="tm-side" id="tm-side" hidden>
      <h4>배속</h4>
      <div class="tm-seg" id="tm-mult">${SIM_SPEEDS.map((x) => `<button type="button" data-x="${x}" aria-pressed="${x === sim.mult}">${x === 1 ? "실제" : `${x}배`}</button>`).join("")}</div>
      <h4>위치 이동</h4>
      <div class="tm-jumps">
        <button type="button" data-jump="start">처음</button><button type="button" data-jump="zone">다음 위험 구간</button>
        <button type="button" data-jump="spot">다음 사고 지점</button><button type="button" data-jump="end">도착 직전</button>
      </div>
      <input id="sim-range" type="range" min="0" max="${Math.round(p.total)}" value="0" step="10" aria-label="주행 위치">
      <h4>보기</h4>
      <div class="tm-toggles">
        <button type="button" id="sim-3d" aria-pressed="${nav.three}">${nav.three ? "3D" : "2D"}</button>
        <label><input type="checkbox" id="sim-follow" checked> 따라가기</label>
        <label><input type="checkbox" id="sim-voice" ${canSpeak ? "checked" : "disabled"}> 음성</label>
        ${canSpeak ? `<button type="button" class="voice-open">목소리 고르기</button>` : ""}
      </div>
      <h4>지도 밝기</h4>
      <div class="tm-seg" id="tm-theme" role="group" aria-label="지도 밝기">${[["auto", "자동"], ["day", "주간"], ["night", "야간"]]
        .map(([k, t]) => `<button type="button" data-theme-opt="${k}" aria-pressed="${nav.theme === k}">${t}</button>`).join("")}</div>
      <p class="tm-sum" id="tm-theme-note"></p>
      <h4>차량</h4>
      <div class="tm-cars" id="tm-cars">${Object.entries(CARS)
        .map(([k, c]) => `<button type="button" data-car="${k}" aria-pressed="${k === nav.car}" title="${c.name}">${carHtml(k)}<span>${c.name}</span></button>`)
        .join("")}</div>
      <p class="tm-sum">위험 구간 ${p.zones.length}곳(${highKm.toFixed(1)}km) · 사고 다발 ${p.spots.length}곳 · 단속카메라 ${p.cams.length}대 · 구간단속 ${p.secs.length}곳${p.turns.length ? "" : " · 회전 안내 자료 없음"}</p>
    </aside>
    <div class="tm-tag">모의 주행 · 실제 내비게이션 아님</div>
    <div class="tm-bar">
      <button type="button" id="sim-close" class="tm-btn" aria-label="모의 주행 끝내기">✕</button>
      <button type="button" id="sim-play" class="tm-btn tm-play" aria-label="재생">▶</button>
      <div class="tm-stat"><b id="sim-left"></b><span>남은 거리</span></div>
      <div class="tm-stat"><b id="tm-eta"></b><span>도착 예정</span></div>
      <button type="button" id="tm-more" class="tm-btn" aria-label="모의 주행 설정" aria-expanded="false">⋯</button>
    </div>`;

  $("#sim-close").onclick = simClose;
  $("#sim-play").onclick = () => (sim.playing ? simPause() : simPlay());
  $("#tm-more").onclick = () => toggleSide();
  $("#sim-range").oninput = (e) => seek(+e.target.value);
  $("#sim-voice").onchange = (e) => { if (!e.target.checked) voiceStop(); };
  $("#tm-mult").onclick = (e) => {
    const b = e.target.closest("button[data-x]");
    if (!b) return;
    sim.mult = +b.dataset.x;
    $("#tm-mult").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b));
  };
  box.querySelector(".tm-jumps").onclick = (e) => {
    const b = e.target.closest("button[data-jump]");
    if (b) jumpTo(b.dataset.jump);
  };
  $("#sim-3d").onclick = (e) => {
    const on = navToggle3D();
    e.target.textContent = on ? "3D" : "2D";
    e.target.setAttribute("aria-pressed", on);
    update(false);
  };
  $("#tm-theme").onclick = (e) => {
    const b = e.target.closest("button[data-theme-opt]");
    if (!b) return;
    navSetTheme(b.dataset.themeOpt, pointAt(p.path, p.cum, sim.pos));
    $("#tm-theme").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b));
    showThemeNote();
  };
  showThemeNote();
  $("#tm-cars").onclick = (e) => {
    const b = e.target.closest("button[data-car]");
    if (!b) return;
    navSetCar(b.dataset.car);
    $("#tm-cars").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b));
  };
}

// 자동일 때 지금 어느 쪽인지와 이유(일출·일몰)를 설정 상자에 적는다
function showThemeNote() {
  const el = $("#tm-theme-note");
  if (!el) return;
  el.textContent = nav.theme === "auto"
    ? `지금 ${nav.night ? "야간" : "주간"} · 해 지면 야간, 해 뜨면 주간 지도로 바뀝니다`
    : `${nav.theme === "night" ? "야간" : "주간"} 지도로 고정`;
}

function toggleSide(force) {
  const side = $("#tm-side");
  if (!side) return;
  side.hidden = force != null ? !force : !side.hidden;
  $("#tm-more").setAttribute("aria-expanded", !side.hidden);
  update(false); // 설정 상자가 열리면 사고 카드를 가린다
}

// 3D 지도를 한 번 누르면 설정 상자를 여닫는다 (navview.js에서 부른다)
function onNavTap() {
  if (sim.mode === "sim" && sim.route) toggleSide();
}

// TMAP의 '경로 중간, 끝 등 원하는 지점으로 이동'을 안전 정보 기준으로
function jumpTo(where) {
  const p = sim.route, pos = sim.pos;
  let to = null;
  if (where === "start") to = 0;
  if (where === "end") to = Math.max(0, p.total - 1500);
  if (where === "zone") to = p.zones.find((z) => z.from - SIM.ALERT_M > pos + 50)?.from;
  if (where === "spot") to = p.spots.find((s) => s.at - SIM.ALERT_M > pos + 50)?.at;
  if (to == null) return hudToast(where === "zone" ? "남은 경로에 위험 구간이 없습니다" : "남은 경로에 사고 다발 지점이 없습니다", 1);
  // 위험 구간·사고 지점은 미리 알림이 들리도록 1.2km 앞에 세운다
  seek(where === "zone" || where === "spot" ? Math.max(0, to - SIM.ALERT_M - 200) : to);
}

function hudToast(text, level) {
  const t = $("#tm-toast");
  if (!t) return;
  t.className = `tm-toast lv${level}`;
  t.textContent = text;
  t.hidden = false;
  clearTimeout(HUD.toastTimer);
  HUD.toastTimer = setTimeout(() => (t.hidden = true), 4500);
}

function hudUpdate(p) {
  const pos = sim.pos;
  const kmh = speedAt(p, pos);
  navUpdate(pointAt(p.path, p.cum, pos), bearingAt(p, pos), kmh, $("#sim-follow").checked);
  $("#tm-speed").textContent = sim.playing ? Math.round(kmh) : 0;
  // 단속 표지: 제한속도 원 + 거리(구간단속이면 남은 거리). 제한속도를 넘으면 속도 원을 빨갛게.
  const cam = camStatus(p, pos), camEl = $("#tm-cam");
  if (cam) {
    camEl.innerHTML = `<span class="tm-limit${cam.limit ? "" : " none"}">${cam.limit || "단속"}</span><small>${
      cam.section ? (cam.left != null ? `구간 ${showDist(cam.left)} 남음` : `구간단속 ${showDist(cam.ahead)}`) : showDist(cam.ahead)}</small>`;
    camEl.hidden = false;
  } else camEl.hidden = true;
  $(".tm-speed").classList.toggle("over", !!(sim.playing && cam?.limit && kmh > cam.limit + 0.5));
  $("#sim-range").value = Math.round(pos);
  $("#sim-left").textContent = showDist(p.total - pos);
  // 도착 시각: 지금 출발해 남은 거리를 TMAP 예상 속도로 달린다고 보고 계산
  const leftSec = p.r.timeSec * ((p.total - pos) / p.total);
  $("#tm-eta").textContent = fmtClock(new Date(Date.now() + leftSec * 1000));

  // 회전 안내판
  const i = p.turns.findIndex((t) => t.at > pos + 1);
  const t = p.turns[i];
  if (t) {
    $("#tm-icon").innerHTML = turnSvg(t.icon);
    $("#tm-dist").textContent = showDist(t.at - pos);
    $("#tm-text").textContent = t.icon === "straight" && t.phrase !== "직진" ? `${t.text} · ${t.phrase}` : t.text;
    const n = p.turns[i + 1];
    const then = $("#tm-then");
    // 바로 이어지는 다음 안내 (같은 자리에 겹친 안내점은 건너뛴다)
    if (n && n.at - t.at >= 30 && n.at - t.at < 1500) {
      then.innerHTML = `${turnSvg(n.icon, 22)}<b>${showDist(n.at - t.at)}</b>`;
      then.hidden = false;
    } else then.hidden = true;
  } else {
    $("#tm-icon").innerHTML = turnSvg("dest");
    $("#tm-dist").textContent = showDist(p.total - pos);
    $("#tm-text").textContent = "목적지";
    $("#tm-then").hidden = true;
  }

  // 현재 구간 등급 (속도 원 아래)
  const seg = p.segs.find((s) => s.from <= pos && pos <= s.to);
  $("#sim-grade").innerHTML = seg ? `<span class="grade g${seg.grade}">${GRADE[seg.grade]}</span>` : "";

  // 위험 알림판: 지금 달리는 구간이 심각·위험이면 '남음', 아니면 1km 안의 다음 심각·위험 구간까지 거리
  // (사고 다발 지점은 그 아래 사고 카드에 따로 표시한다: sim.js accCard)
  const warn = $("#tm-warn");
  const inside = seg && seg.grade >= 3 ? p.zones.find((x) => x.from <= pos && pos < x.to) : null;
  const nextHigh = inside ? null : p.segs.find((x) => x.grade >= 3 && x.from > pos && x.from - pos <= SIM.ALERT_M);
  if (inside || nextHigh) {
    const g = inside ? seg.grade : nextHigh.grade;
    warn.className = `tm-warn g${g}`;
    warn.innerHTML = `<span class="tm-tri">!</span><div><b>${GRADE[g]} 구간</b><span>${inside ? `${showDist(inside.to - pos)} 남음` : `${showDist(nextHigh.from - pos)} 앞`}</span></div>`;
    warn.hidden = false;
  } else warn.hidden = true;

  // 회전 음성 안내
  if (sim.playing && t && !t.said && t.at - pos <= turnAhead(t)) {
    t.said = true;
    const d = sayDist(t.at - pos);
    if (t.icon === "dest") speak(`${d} 앞 목적지입니다.`);
    else if (t.phrase !== "직진") speak(`${d} 앞, ${t.text}에서 ${t.phrase}입니다.`);
  }
  // 쉼터 안내 (1km 앞)
  const rest = p.rests.find((x) => !x.said && x.at > pos && x.at - pos <= 1000);
  if (sim.playing && rest) {
    rest.said = true;
    const said = rest.text.replace(/\s*\(.*?\)\s*$/, ""); // '충주휴게소 (마산방향)' → '충주휴게소'
    alert_(
      `${showDist(rest.at - pos)} 앞 ${rest.text}${rest.pick ? " · 휴식 권장" : ""}`,
      `${sayDist(rest.at - pos)} 앞에 ${said}${said.endsWith(rest.phrase) ? "" : ` ${rest.phrase}`}가 있습니다. ${rest.pick ? "휴식 계획에 따라 이곳에서 쉬어 가기를 권합니다." : "졸리면 쉬어 가세요."}`,
      1
    );
  }
}

// 위치를 옮기면 지난 안내점은 다시 읽지 않는다 (바로 앞 안내점은 다시 읽는다)
function hudSeek(p) {
  for (const t of [...(p.turns || []), ...(p.rests || [])]) t.said = t.at <= sim.pos;
}
