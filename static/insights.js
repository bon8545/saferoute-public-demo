// SafeRoute.AI 비교 보조 — 경로 비교 요약표, 시간대별 과거 사고 패턴, 휴게소·졸음쉼터 계획.
// 비교 결과에 이미 들어 있는 사고 지점(accidents.points)과 TMAP 안내점을 쓰고, 휴게소만 /api/rests로 따로 받는다.

// ---------- 출발 시각 ----------
// state.depart가 없으면 '지금 출발'. 시간대 패턴과 휴게소 도착 예정 시각이 이 값을 쓴다.
const departAt = () => state.depart || new Date();
const pad2 = (n) => String(n).padStart(2, "0");
const toLocalInput = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
const clockText = (d) => d.toLocaleTimeString("ko-KR", { hour: "numeric", minute: "2-digit" });
const DAYS = "일월화수목금토";

// ---------- 시간대별 과거 사고 ----------
// 한 경로의 진행 방향 사고는 보통 100~200건이라 요일 7개 × 24시간으로 나누면 칸마다 0~1건이 된다.
// 그래서 평일/주말 × 4시간 단위 6칸으로 묶는다. 공휴일은 구분하지 않는다(토·일만 주말).
const BANDS = ["0~4시", "4~8시", "8~12시", "12~16시", "16~20시", "20~24시"];
const DAYTYPE = ["평일", "주말"];
const isWeekend = (d) => d.getDay() === 0 || d.getDay() === 6;
const cellOf = (d) => [isWeekend(d) ? 1 : 0, Math.floor(d.getHours() / 4)];
const FEW = 30; // 경로 전체 사고가 이보다 적으면 시간대 비교는 참고만

function accPoints(r) {
  return r.accidents?.available ? (r.accidents.points || []).filter((a) => a.date && a.time) : [];
}

function topCause(list) {
  const n = {};
  list.forEach((a) => a.cause && (n[a.cause] = (n[a.cause] || 0) + 1));
  return Object.entries(n).sort((a, b) => b[1] - a[1])[0]?.[0] || "";
}

function timePattern(points) {
  const cells = DAYTYPE.map(() => BANDS.map(() => []));
  for (const a of points) {
    const d = new Date(`${a.date}T${a.time.length === 5 ? a.time : "00:00"}:00`);
    if (Number.isNaN(d)) continue;
    const [w, b] = cellOf(d);
    cells[w][b].push(a);
  }
  const years = points.map((a) => a.date.slice(0, 4)).sort();
  return { cells, total: points.length, years: years.length ? [years[0], years[years.length - 1]] : null };
}

// 출발부터 도착까지 지나는 (평일/주말, 시간대) 칸
function travelCells(depart, sec) {
  const seen = new Map();
  for (let t = 0; t <= sec; t += 900) {
    const [w, b] = cellOf(new Date(depart.getTime() + t * 1000));
    seen.set(`${w}-${b}`, [w, b]);
  }
  const [w, b] = cellOf(new Date(depart.getTime() + sec * 1000));
  seen.set(`${w}-${b}`, [w, b]);
  return [...seen.values()];
}

function travelStats(r, depart) {
  const pat = timePattern(accPoints(r));
  const cells = travelCells(depart, r.timeSec);
  const list = cells.flatMap(([w, b]) => pat.cells[w][b]);
  return { pat, cells, list, deaths: list.reduce((n, a) => n + (a.dead || 0), 0), cause: topCause(list) };
}

function cellLabel(cells) {
  const byDay = {};
  cells.forEach(([w, b]) => (byDay[w] = byDay[w] || []).push(b));
  return Object.entries(byDay)
    .map(([w, bs]) => `${DAYTYPE[w]} ${bs.length === 1 ? BANDS[bs[0]] : `${BANDS[bs[0]].split("~")[0]}~${BANDS[bs[bs.length - 1]].split("~")[1]}`}`)
    .join(", ");
}

function renderTimePattern(r) {
  const box = $("#time-pattern");
  if (!box) return;
  const pts = accPoints(r);
  const depart = departAt();
  const head = `<div class="depart-row"><label for="depart">출발 시각</label>
      <input type="datetime-local" id="depart" value="${toLocalInput(depart)}">
      <button type="button" id="depart-now" class="ghost">지금</button>
      <span class="sub">${DAYS[depart.getDay()]}요일 · 도착 예정 ${clockText(new Date(depart.getTime() + r.timeSec * 1000))}</span></div>`;
  if (!r.accidents?.available || !pts.length) {
    box.innerHTML = head + `<div class="unavailable">이 경로에서 시각이 기록된 사고가 없어 시간대 패턴을 만들 수 없습니다.</div>`;
    return bindDepart(r);
  }
  const st = travelStats(r, depart);
  const { pat } = st;
  const on = new Set(st.cells.map(([w, b]) => `${w}-${b}`));
  // 칸 색은 하루당 건수로 칠한다 (평일은 5일, 주말은 2일치 합계라 건수만 비교하면 평일이 늘 많아 보인다)
  const rate = (w, b) => pat.cells[w][b].length / (w ? 2 : 5);
  const maxRate = Math.max(...[0, 1].flatMap((w) => BANDS.map((_, b) => rate(w, b))), 1e-9);
  const rows = DAYTYPE.map((name, w) => `<tr><th>${name}</th>${BANDS.map((_, b) => {
    const c = pat.cells[w][b], dead = c.reduce((n, a) => n + (a.dead || 0), 0);
    const alpha = (0.08 + 0.6 * (rate(w, b) / maxRate)).toFixed(2);
    return `<td class="${on.has(`${w}-${b}`) ? "on" : ""}" style="--a:${alpha}" title="${name} ${BANDS[b]} · 사고 ${c.length}건 · 사망자 ${dead}명${c.length ? ` · 주원인 ${esc(topCause(c))}` : ""}">
      <b>${c.length}</b>${dead ? `<small class="dead">사망 ${dead}</small>` : ""}</td>`;
  }).join("")}</tr>`).join("");
  const share = Math.round((st.list.length / pat.total) * 100);
  box.innerHTML = head + `
    <p class="note"><b>예측이 아니라 과거 사고 통계입니다.</b> ${pat.years ? `${pat.years[0]}~${pat.years[1]}년` : ""} 이 경로(진행 방향) 사고 ${pat.total}건을 사고 시각으로 나눴습니다. 진한 칸일수록 하루당 사고가 많은 시간대이고, 테두리 칸이 이번 주행 시간대입니다.</p>
    <div class="table-wrap"><table class="tp"><thead><tr><th></th>${BANDS.map((b) => `<th>${b}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>
    <p class="tp-sum">이번 주행 시간대(${cellLabel(st.cells)}): 과거 사고 <b>${st.list.length}건</b>(이 경로 전체의 ${share}%) · 사망자 <b>${st.deaths}명</b>${st.cause ? ` · 주원인 <b>${esc(st.cause)}</b>` : ""}</p>
    ${pat.total < FEW ? `<p class="note warn">사고가 ${pat.total}건뿐이라 시간대별 차이는 우연일 수 있습니다. 참고로만 보세요.</p>` : ""}
    <p class="note">공휴일은 구분하지 않았습니다(토·일만 주말). 사고 시각은 원본 CSV 기준이며 차종은 나누지 않았습니다.</p>`;
  bindDepart(r);
}

function bindDepart(r) {
  const redraw = () => { renderTimePattern(r); renderRestPlan(r); renderSummary(); };
  $("#depart")?.addEventListener("change", (e) => {
    const d = new Date(e.target.value);
    state.depart = Number.isNaN(d.getTime()) ? null : d;
    redraw();
  });
  $("#depart-now")?.addEventListener("click", () => { state.depart = null; redraw(); });
}

// ---------- 경로 위 거리 → 출발 후 시간 ----------
// TMAP 도로 구간별 예상 속도(profile)로 적분하고, 합이 TMAP 예상 시간과 같아지게 맞춘다.
function timeline(r) {
  if (r._tl) return r._tl;
  const path = r.coords, cum = [0];
  for (let i = 1; i < path.length; i++) cum.push(cum[i - 1] + hav(path[i - 1], path[i]));
  const total = cum[cum.length - 1] || 1;
  const scale = r.distanceM ? total / r.distanceM : 1;
  const prof = (r.profile || []).map(([a, k]) => [a * scale, Math.max(5, k)]);
  const rawAt = (pos) => {
    if (!prof.length) return pos;
    let t = 0;
    for (let i = 0; i < prof.length; i++) {
      const a = prof[i][0], b = i + 1 < prof.length ? prof[i + 1][0] : total;
      if (pos <= a) break;
      t += (Math.min(pos, b) - a) / (prof[i][1] / 3.6);
    }
    return t;
  };
  const k = r.timeSec / Math.max(rawAt(total), 1);
  r._tl = { path, cum, total, secAt: (pos) => rawAt(pos) * k };
  return r._tl;
}

// ---------- 휴게소·졸음쉼터 계획 ----------
const REST_KEY = "saferoute.restEvery.v1";
const REST_CHOICES = [90, 120, 150, 180]; // 분
const fmtEvery = (m) => `${Math.floor(m / 60)}시간${m % 60 ? ` ${m % 60}분` : ""}`;
function restEvery() {
  try { return REST_CHOICES.includes(+localStorage.getItem(REST_KEY)) ? +localStorage.getItem(REST_KEY) : 120; } catch { return 120; }
}

async function loadRests(r) {
  if (r.restAreas || r._restLoading) return;
  r._restLoading = true;
  try {
    const body = JSON.stringify({ ...JSON.parse(state.body), routeId: r.id });
    r.restAreas = await api("/api/rests", { method: "POST", headers: { "Content-Type": "application/json" }, body });
  } catch (e) {
    r.restAreas = { available: false, reason: e.message };
  }
  r._restLoading = false;
  if (!state.result?.routes.includes(r)) return; // 그사이 다른 비교를 했으면 버린다
  if (state.selected === r.id) renderRestPlan(r);
  renderSummary();
}

// 경로 위 쉴 곳 목록 (출발 후 거리·시간 순)
function restStops(r) {
  const tl = timeline(r);
  const shelters = (r.turns || []).filter((t) => t.turn === 150).map((t) => ({ kind: "졸음쉼터", name: t.text, lon: t.lon, lat: t.lat }));
  const areas = r.restAreas?.available ? r.restAreas.items.map((x) => ({ kind: "휴게소", name: x.name, lon: x.lon, lat: x.lat })) : [];
  return [...areas, ...shelters]
    .map((s) => { const at = project(tl.path, tl.cum, [s.lon, s.lat]).along; return { ...s, at, sec: tl.secAt(at) }; })
    .filter((s) => s.at > 500 && s.at < tl.total - 500)
    .sort((a, b) => a.at - b.at);
}

// 휴식 간격 안에서 가장 늦게 닿는 곳을 고른다. 같은 구간이면 휴게소를 먼저(화장실·식당·주유).
function planStops(stops, totalSec, everySec) {
  const picks = [];
  let last = 0;
  while (totalSec - last > everySec) {
    const win = stops.filter((s) => s.sec > last + 60 && s.sec - last <= everySec);
    const late = win.filter((s) => s.sec >= last + everySec - 1800); // 간격 끝 30분 안이면 휴게소 우선
    const pick = [...late].reverse().find((s) => s.kind === "휴게소") || win[win.length - 1];
    if (pick) { picks.push({ ...pick, over: false }); last = pick.sec; continue; }
    const next = stops.find((s) => s.sec > last + 60);
    if (!next) break;
    picks.push({ ...next, over: true }); // 간격 안에 쉴 곳이 없으면 가장 가까운 다음 곳
    last = next.sec;
  }
  return picks;
}

function restPlan(r) {
  const stops = restStops(r);
  const every = restEvery() * 60;
  const picks = planStops(stops, r.timeSec, every);
  const keys = new Set(picks.map((p) => `${p.kind}${p.name}`));
  stops.forEach((s) => { s.pick = keys.has(`${s.kind}${s.name}`); s.over = picks.find((p) => p.name === s.name)?.over; });
  return { stops, picks, every };
}

function renderRestPlan(r) {
  const box = $("#rest-plan");
  if (!box) return;
  loadRests(r);
  const { stops, picks, every } = restPlan(r);
  const depart = departAt();
  const sel = `<label class="rest-every">휴식 간격 <select id="rest-every">${REST_CHOICES.map((m) => `<option value="${m}" ${m === every / 60 ? "selected" : ""}>${fmtEvery(m)}</option>`).join("")}</select></label>`;
  const status = r._restLoading ? `<p class="note loading">TMAP에서 경로 위 휴게소를 찾는 중입니다…</p>`
    : r.restAreas && !r.restAreas.available ? `<p class="note">휴게소: ${esc(r.restAreas.reason)}</p>` : "";
  if (r.timeSec < 3600 && !stops.length) {
    box.innerHTML = `<p class="note">주행 시간이 짧고 경로 위 휴게소·졸음쉼터가 없습니다.</p>${status}`;
    return;
  }
  const rows = stops.map((s) => `<tr class="${s.pick ? "pick" : ""}">
      <td>${s.pick ? `<span class="star" title="휴식 권장">★</span>` : ""}</td>
      <td><span class="kind ${s.kind === "휴게소" ? "k-area" : "k-shelter"}">${s.kind}</span> ${esc(s.name)}</td>
      <td>${fmtKm(s.at)}</td><td>${fmtMin(s.sec)}</td><td>${clockText(new Date(depart.getTime() + s.sec * 1000))}</td></tr>`).join("");
  const advice = picks.length
    ? `권장 휴식 ${picks.length}회: ${picks.map((p) => `${esc(p.name)}(출발 후 ${fmtMin(p.sec)}${p.over ? ", 간격 초과" : ""})`).join(" → ")}`
    : r.timeSec <= every ? `예상 주행 ${fmtMin(r.timeSec)}로 휴식 간격(${fmtEvery(every / 60)})보다 짧아 권장 휴식은 없습니다.` : "간격에 맞는 쉴 곳이 없습니다.";
  box.innerHTML = `<div class="rest-head">${sel}<span class="sub">${esc(advice)}</span></div>
    ${stops.length ? `<div class="table-wrap"><table class="rest"><thead><tr><th></th><th>쉴 곳</th><th>출발 후 거리</th><th>출발 후 시간</th><th>도착 예정</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
    ${status}
    <p class="note">고속도로 휴게소·졸음쉼터는 진행 방향 경로 위(경로선에서 수백 m 안)에 있어 따로 돌아가지 않습니다. 시각은 쉬는 시간을 빼고 TMAP 예상 속도로 계산했습니다. 출처: 휴게소 ${r.restAreas?.available ? esc(r.restAreas.source) : "-"}, 졸음쉼터 TMAP 경로 안내점.</p>`;
  $("#rest-every").addEventListener("change", (e) => {
    try { localStorage.setItem(REST_KEY, e.target.value); } catch { /* 저장 못 해도 이번 화면에는 반영 */ }
    renderRestPlan(r);
    renderSummary();
  });
}

// ---------- 사고 자료가 없는 구간 ----------
// 민자고속도로처럼 한국도로공사 사고 CSV에 없는 고속도로 구간. 사고가 없어서가 아니라 기록이 없어서 0건으로 보이므로,
// 그 구간은 공단 위험지수(노선 구분 없이 조회됨)로만 판단하도록 따로 보여 준다.
function accGaps(r) {
  const gaps = r.accidents?.available ? r.accidents.gaps || [] : [];
  if (!gaps.length) return [];
  const tl = timeline(r);
  const k = r.distanceM ? tl.total / r.distanceM : 1; // 서버(원본 경로선) 거리 → 화면 경로선 거리
  const segs = r.risk?.available ? r.risk.segments.map((s) => {
    const a = project(tl.path, tl.cum, s.coords[0]).along, b = project(tl.path, tl.cum, s.coords[s.coords.length - 1]).along;
    return { from: Math.min(a, b), to: Math.max(a, b), value: s.value, grade: s.grade };
  }) : [];
  return gaps.map((g) => {
    const from = g.fromM * k, to = g.toM * k;
    let len = 0, vsum = 0, gsum = 0, high = 0;
    for (const s of segs) {
      const o = Math.min(to, s.to) - Math.max(from, s.from);
      if (o <= 0) continue;
      len += o; vsum += s.value * o; gsum += s.grade * o;
      if (s.grade >= 3) high += o;
    }
    const grade = len ? Math.round(gsum / len) : null;
    return { ...g, from, to, coveredKm: len / 1000, mean: len ? Math.round((vsum / len) * 100) / 100 : null, grade, highKm: high / 1000 };
  });
}

const gapRiskText = (r, g) =>
  r.risk?.pending ? "공단 위험지수 받는 중"
    : g.mean == null ? "공단 위험지수도 확인 불가"
    : `공단 위험지수 평균 ${g.mean} (${GRADE[g.grade]}) · 심각·위험 ${g.highKm.toFixed(1)}km${g.coveredKm < g.km * 0.9 ? ` · 지수 확인 ${g.coveredKm.toFixed(1)}km` : ""}`;

// 경로 카드에 붙는 한 줄
function gapShort(r) {
  const gaps = r.accidents?.available ? r.accidents.gaps || [] : [];
  if (!gaps.length) return "";
  const km = gaps.reduce((a, g) => a + g.km, 0);
  return ` · 사고 자료 없는 구간 ${km.toFixed(1)}km`;
}

// 경로 상세 사고 이력 아래 상자
function gapHtml(r) {
  const gaps = accGaps(r);
  if (!gaps.length) return "";
  return `<div class="gap-box"><b>사고 자료가 없는 구간 ${gaps.length}곳 — 공단 위험지수로만 판단하세요</b>
    <ul>${gaps.map((g) => `<li><b>${esc(g.name)} ${g.km}km</b> <span class="sub">(출발 후 ${fmtKm(g.from)}~${fmtKm(g.to)})</span> · ${gapRiskText(r, g)}</li>`).join("")}</ul>
    <p class="note">민자고속도로 등 한국도로공사가 관리하지 않는 노선은 사고 CSV에 없습니다. 이 구간의 사고 0건은 "사고가 없었다"가 아니라 "기록이 없다"는 뜻입니다. 위험 구간 음성 안내는 이 구간에서도 똑같이 나옵니다.</p></div>`;
}

// ---------- TAAS 사고다발지역 (출발·도착 근처 시내 도로) ----------
// 도로공사 사고 CSV는 고속도로만 담으므로, 시내·일반도로 구간은 도로교통공단 TAAS 다발지역·위험지역으로 채운다.
async function loadTaas(r) {
  if (r.taas || r._taasLoading) return;
  r._taasLoading = true;
  try {
    const body = JSON.stringify({ ...JSON.parse(state.body), routeId: r.id });
    r.taas = await api("/api/taas", { method: "POST", headers: { "Content-Type": "application/json" }, body });
  } catch (e) {
    r.taas = { available: false, reason: e.message };
  }
  r._taasLoading = false;
  if (!state.result?.routes.includes(r)) return;
  if (state.selected === r.id) { renderTaas(r); drawTaas(r); }
  renderSummary();
}

const TAAS_KIND_LABEL = { 지자체별: "사고다발", 위험지역: "위험지역", 음주: "음주", 결빙: "결빙", 연휴: "연휴", 화물차: "화물차" };
const taasTags = (s) => s.detail.map((d) => `<span class="ttag t-${d.kind}">${TAAS_KIND_LABEL[d.kind] || d.kind} ${d.count}건${d.dead ? ` · 사망 ${d.dead}` : ""}</span>`).join(" ");

function renderTaas(r) {
  const box = $("#taas-box");
  if (!box) return;
  const t = r.taas;
  if (r._taasLoading || (!t && state.result?.mode === "live" && state.status?.sources?.taas)) {
    box.innerHTML = `<p class="note loading">도로교통공단 TAAS에서 경로 주변 시내 사고다발지역을 찾는 중입니다…</p>`;
    return;
  }
  if (!t || !t.available) {
    box.innerHTML = `<p class="note">${esc(t?.reason || "TAAS 인증키가 없거나 데모 모드라 시내 사고다발지역을 조회하지 않았습니다.")}</p>`;
    return;
  }
  const tl = timeline(r), k = r.distanceM ? tl.total / r.distanceM : 1;
  const rows = t.spots.map((s) => `<tr data-lon="${s.lon}" data-lat="${s.lat}">
      <td>${fmtKm(s.along * k)}</td><td><b>${esc(s.name)}</b>${s.causes.length ? `<br><small>원인: ${esc(s.causes.join(", "))}</small>` : ""}</td>
      <td>${taasTags(s)}</td><td>${s.count}건</td><td>${s.dead ? `<b class="dead">${s.dead}명</b>` : "0명"}</td></tr>`).join("");
  box.innerHTML = t.spots.length
    ? `<p class="note">경로 150m 안 ${t.spots.length}곳 · 고속도로 밖 시내·일반도로 구간을 채우는 자료입니다 (도로공사 사고 CSV에는 없음).</p>
      <div class="table-wrap"><table class="taas"><thead><tr><th>출발 후</th><th>지점</th><th>종류</th><th>사고</th><th>사망</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="note">기준: ${Object.values(t.basis).map(esc).join(" · ")}. 다발지역은 반경 안 사고 건수 기준을 넘는 곳만 나오므로, 목록에 없다고 사고가 없었다는 뜻은 아닙니다. 출처 ${esc(t.source)}.</p>`
    : `<p class="note">경로 150m 안에 TAAS 사고다발지역·위험지역이 없습니다. (조회한 시군구 ${t.regions.length}곳)</p>`;
  box.querySelectorAll("tr[data-lon]").forEach((tr) => tr.addEventListener("click", () => mapTo(+tr.dataset.lat, +tr.dataset.lon, 16)));
}

// 지도: 선택 경로의 TAAS 지점을 주황 네모(사고 건수)로, 도로공사 사고 점과 구분한다
function drawTaas(r) {
  if (!r?.taas?.available || r.id !== state.selected) return mapMarkers("taas", []);
  mapMarkers("taas", r.taas.spots.map((s) => {
    const tip = `${s.name} · ${s.detail.map((d) => `${TAAS_KIND_LABEL[d.kind]} ${d.count}건`).join(", ")}${s.causes.length ? ` · ${s.causes.join(", ")}` : ""} (TAAS)`;
    const el = document.createElement("button");
    el.type = "button";
    el.className = "taas-mark";
    el.title = tip;
    el.setAttribute("aria-label", tip);
    el.innerHTML = `<span>${s.count}</span>`;
    return { lon: s.lon, lat: s.lat, el, popup: tip };
  }));
}

// 모의주행·주행 안내 음성 문장: [화면 한 줄, 음성]
function taasTalk(s, ahead) {
  const tags = s.detail.map((d) => d.kind);
  const tips = [];
  const cause = s.causes.map((c) => CAUSE[c.replace(/\s/g, "")]).find(Boolean);
  if (cause) tips.push(cause[1]);
  if (tags.includes("결빙") && [11, 12, 1, 2, 3].includes(new Date().getMonth() + 1)) tips.push("겨울철 노면 결빙 사고가 잦은 곳입니다.");
  if (tags.includes("화물차")) tips.push("화물차 사고가 잦은 곳입니다.");
  if (!tips.length) tips.push("속도를 줄이고 주변을 잘 살피세요.");
  const place = s.name.replace(/\s*부근$/, "");
  const show = `${showDist(ahead)} 앞 ${s.name} · ${s.detail.map((d) => `${TAAS_KIND_LABEL[d.kind]} ${d.count}건`).join(", ")}`;
  const say = `${sayDist(ahead)} 앞, ${place} 부근은 사고가 잦은 곳입니다. 사고 ${s.count}건${s.dead ? `, 사망자 ${s.dead}명` : ""}. ${tips.join(" ")}`;
  return [show, say];
}

// ---------- 경로 비교 요약표 ----------
function renderSummary() {
  const box = $("#summary");
  const res = state.result;
  if (!box) return;
  if (!res) { box.hidden = true; return; }
  const { rows } = ranked();
  const depart = departAt();
  const open = box.querySelector("details")?.open ?? false;
  const cols = rows.map(({ r }) => {
    const risk = r.risk, acc = r.accidents, pts = accPoints(r);
    const tr = travelStats(r, depart);
    if (res.mode === "live") loadRests(r); // 요약표의 권장 휴식을 채우려고 후보마다 받는다 (TMAP 장소검색 수 회)
    if (res.mode === "live" && state.status?.sources?.taas) loadTaas(r);
    const plan = res.mode !== "live" || (r.restAreas && !r._restLoading) ? restPlan(r) : null;
    return {
      id: r.id,
      name: r.labels.map(labelText).join(" · "),
      time: fmtMin(r.timeSec),
      dist: fmtKm(r.distanceM),
      fare: r.fare ? `${r.fare.toLocaleString()}원` : "-",
      risk: risk.available ? `${risk.meanValue} (${risk.meanGradeLabel})` : risk.pending ? "조회 중" : "확인 불가",
      high: risk.available ? `${risk.highKm}km` : "-",
      acc: acc.available ? `${acc.total}건` : "확인 불가",
      dead: acc.available ? `${acc.dead}명` : "-",
      cause: acc.available && pts.length ? topCause(pts) || "-" : "-",
      band: acc.available && pts.length ? `${tr.list.length}건 · 사망 ${tr.deaths}명` : "-",
      taas: r.taas?.available ? (r.taas.spots.length ? `${r.taas.spots.length}곳 (최다 ${[...r.taas.spots].sort((a, b) => b.count - a.count)[0].name} ${Math.max(...r.taas.spots.map((s) => s.count))}건)` : "없음") : r._taasLoading ? "찾는 중" : "-",
      gap: acc.available ? (accGaps(r).map((g) => `${g.name.replace(/\s*고속도로$/, "")} ${g.km}km${g.mean != null ? ` (지수 ${g.mean} ${GRADE[g.grade]})` : ""}`).join(", ") || "없음") : "-",
      rest: plan ? (plan.picks.length ? `${plan.picks.length}회 (${plan.picks.map((p) => p.name).join(", ")})` : "없음") : r._restLoading ? "찾는 중" : "-",
    };
  });
  const lines = [
    ["소요시간", "time"], ["거리", "dist"], ["통행료", "fare"], ["평균 위험지수(등급)", "risk"], ["심각·위험 구간", "high"],
    ["사고 이력(진행 방향)", "acc"], ["사고 자료 없는 구간", "gap"], ["시내 사고다발지점 (TAAS)", "taas"], ["사망자", "dead"], ["주원인", "cause"],
    [`출발 시간대 과거 사고 (${cellLabel(travelCells(depart, rows[0]?.r.timeSec || 0)) || "-"})`, "band"], [`권장 휴식 (${fmtEvery(restEvery())}마다)`, "rest"],
  ];
  const sortName = { time: "시간 우선", balanced: "균형(0.5×시간 + 0.5×위험)", safe: "안전 우선" }[state.sort];
  box.hidden = false;
  box.innerHTML = `<details ${open ? "open" : ""}><summary>경로 비교 요약표</summary>
    <div class="sum-actions"><button type="button" id="sum-print" class="ghost">인쇄 · PDF 저장</button></div>
    <div class="table-wrap"><table class="sum">
      <thead><tr><th></th>${cols.map((c, i) => `<th class="${c.id === state.selected ? "sel" : ""}">${i + 1}. ${esc(c.name)}${c.id === state.selected ? " <small>(선택)</small>" : ""}</th>`).join("")}</tr></thead>
      <tbody>${lines.map(([label, k]) => `<tr><th>${esc(label)}</th>${cols.map((c) => `<td class="${c.id === state.selected ? "sel" : ""}">${esc(c[k])}</td>`).join("")}</tr>`).join("")}</tbody>
    </table></div>
    <p class="note">${esc(res.start.name)} → ${esc(res.end.name)} · 차종 ${esc(res.vehicle?.label || state.status.vehicleTypes[res.vhctyCd])} · 정렬 ${sortName} · 출발 ${depart.toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" })}${state.depart ? "" : "(지금)"}</p>
    <p class="note">출처: 경로 ${esc(res.sources.routes)} · 위험지수 ${esc(res.sources.risk)} · 사고 ${esc(res.sources.accidents)}(한국도로공사, 차종 구분 없음) · 조회 ${fmtTime(res.queriedAt)}${res.mode === "demo" ? " · <b>데모(가상 데이터)</b>" : ""}</p>
    <p class="note">위험지수는 조회 시점 값이고, 사고는 과거 기록입니다. 안전을 보장하지 않습니다.</p>
  </details>`;
  $("#sum-print").addEventListener("click", () => {
    box.querySelector("details").open = true;
    document.body.classList.add("print-summary");
    window.print();
  });
}
window.addEventListener("afterprint", () => document.body.classList.remove("print-summary"));
