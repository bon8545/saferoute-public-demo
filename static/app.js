// SafeRoute.AI 안심경로 비교 — 화면 로직
const GRADE = { 1: "안전", 2: "주의", 3: "심각", 4: "위험" };
const GRADE_COLOR = { 1: "#5ba88a", 2: "#d4a72c", 3: "#e2702b", 4: "#d63a3a" }; // 공단 등급 색 (style.css --g1~4와 같게)
const $ = (s) => document.querySelector(s);

const state = {
  status: null,
  start: null,
  end: null,
  result: null,
  sort: "balanced",
  selected: null,
  token: 0,
  baseMessage: "",
  userPicked: false,
  body: "", // 마지막 비교 요청 (휴게소·새 경로 조회에 다시 쓴다)
  depart: null, // 출발 시각 (없으면 지금)
};

// ---------- 지도 ----------
// 지도 엔진은 basemap.js(MapLibre GL). 여기서는 mapTo · mapFit · mapSet 등만 부른다.

// ---------- 내 위치 ----------
// state.view: "auto"(기본, 출발지 근처면 내 위치) · "me"(◎를 누름) · "all"(⤢를 누름)
// 비교 화면을 열면 내 위치를 파란 점으로 보여주고 그 주변으로 확대한다(전국 지도 대신).
// 경로를 비교한 뒤에도 내 위치 확대를 유지한다. 단, 내 위치가 출발지에서 멀면(다른 곳에서 출발하는 경로를 미리 보는 경우)
// 확대해도 경로가 안 보이므로 경로 전체를 보여준다. ⤢ 버튼은 경로 전체, ◎ 버튼은 내 위치로 바꾼다.
const ME_ZOOM = 15;
const ME_NEAR_START_M = 5000;
// 사고 자료 기간: {from:"2023-01-01", to:"2025-12-31"} → "2023.01~2025.12"
const periodText = (p) => `${p.from.slice(0, 7).replace("-", ".")}~${p.to.slice(0, 7).replace("-", ".")}`;

function drawMe() {
  mapDrawMe(state.here);
}

// zoom: 찾은 뒤 내 위치로 확대할지, quiet: 실패해도 안내하지 않을지(페이지를 열 때)
function locateMe({ zoom = true, quiet = false } = {}) {
  if (!window.isSecureContext || !("geolocation" in navigator)) {
    if (!quiet) setMessage("이 주소에서는 위치를 쓸 수 없습니다. PC는 http://localhost:8000, 휴대폰은 https 주소(…:8443)로 접속하세요.", true);
    return;
  }
  $("#me-btn")?.classList.add("busy");
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      $("#me-btn")?.classList.remove("busy");
      const c = pos.coords;
      state.here = { lat: c.latitude, lon: c.longitude, acc: c.accuracy || 0, at: Date.now() };
      drawMe();
      if (zoom && (!state.result || keepMe())) mapTo(c.latitude, c.longitude, c.accuracy > 2000 ? 12 : ME_ZOOM);
    },
    (e) => {
      $("#me-btn")?.classList.remove("busy");
      if (quiet) return;
      const why = { 1: "위치 권한이 거부되었습니다. 주소창 왼쪽의 사이트 설정에서 위치를 허용해 주세요.", 2: "위치를 찾을 수 없습니다.", 3: "위치 응답이 늦습니다. 잠시 뒤 다시 눌러 주세요." }[e.code] || e.message;
      setMessage(why, true);
    },
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
  );
}

// ◎ 내 위치로 확대 · ⤢ 경로 전체 보기 (경로를 비교한 뒤에만 보인다)
mapButtons([
  { id: "me-btn", text: "◎", label: "내 위치로 확대", onClick: () => {
    state.view = "me";
    if (state.here && Date.now() - state.here.at < 60000) mapTo(state.here.lat, state.here.lon, Math.max(map.getZoom(), ME_ZOOM));
    locateMe();
  } },
  { id: "all-btn", text: "⤢", label: "경로 전체 보기", hidden: true, onClick: () => { state.view = "all"; fitRoutes(); } },
]);

function fitRoutes() {
  const res = state.result;
  if (res) mapFit(res.routes.flatMap((r) => r.coords));
}

// 내 위치 확대를 유지할지: 사용자가 ⤢를 누르지 않았고, 내 위치가 출발지 근처일 때
function keepMe() {
  const h = state.here, res = state.result;
  if (!h || state.view === "all") return false;
  if (state.view === "me") return true; // ◎을 직접 눌렀으면 멀어도 내 위치
  return !res || hav([h.lon, h.lat], [res.start.lon, res.start.lat]) <= ME_NEAR_START_M;
}

// ---------- 유틸 ----------
const fmtMin = (s) => {
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)}시간 ${m % 60}분` : `${m}분`;
};
const fmtKm = (m) => `${(m / 1000).toFixed(1)}km`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
// "추천"은 TMAP 탐색 옵션 이름이지 안전 판단이 아니다. 화면에서는 출처를 붙여 오해를 막는다.
const labelText = (l) => (l === "추천" ? "TMAP 추천" : l === "화물차 경로" ? "TMAP 화물차 경로" : l);
const fmtTime = (iso) => new Date(iso).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" });

function setMessage(text, isError = false) {
  const el = $("#message");
  el.textContent = text || "";
  el.classList.toggle("error", isError);
}

async function api(path, opts) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `요청 실패 (${r.status})`);
  return body;
}

// ---------- 상태 표시 ----------
async function loadStatus() {
  const s = await api("/api/status");
  state.status = s;
  const src = s.sources;
  const b = (ok, label) => `<span class="badge ${ok ? "ok" : "no"}">${label}</span>`;
  $("#mode").innerHTML =
    (s.mode === "demo" ? `<span class="badge demo">데모 · 가상 데이터</span>` : "") +
    b(src.tmap, "TMAP") + b(src.koroad, "공단 위험지수") + b(src.accidentCsv, "사고 CSV") + b(src.milepostCsv, "이정 좌표") + b(src.asos, "ASOS") + b(src.taas, "TAAS");
  if (src.vworld) mapUseVworld();
  $("#vhcty").innerHTML = Object.entries(s.vehicleTypes).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
  fillVclass();
  if (s.mode === "demo") {
    setPlace("start", s.demoStart);
    setPlace("end", s.demoEnd);
    if (s.publicDemo) {
      setMessage("데모 모드입니다. 경로·위험지수·사고·날씨는 가상 데이터입니다. 이 공개 데모는 .env를 읽지 않으므로 키를 추가해도 실제 데이터로 전환되지 않습니다.");
    } else {
      setMessage("데모 모드입니다. 경로·위험지수·사고·날씨가 모두 가상 값입니다. .env에 키를 넣으면 실제 데이터로 바뀝니다.");
    }
  }
}

// 차종 아래 세부 구분(통행료 종별·화물차 제원). 고를 것이 하나뿐이면 숨긴다.
function fillVclass() {
  const list = state.status.vehicleClasses?.[$("#vhcty").value] || [];
  $("#vclass").innerHTML = list.map((c) => `<option value="${c.id}">${esc(c.label)}</option>`).join("");
  $("#vclass-field").hidden = list.length < 2;
}
$("#vhcty").addEventListener("change", fillVclass);

// ---------- 장소 검색 ----------
function setPlace(which, p) {
  state[which] = p;
  $(`#${which}`).value = p ? p.name : "";
}

// ---------- 최근 검색 (이 기기의 브라우저에만 저장) ----------
const HISTORY_KEY = "saferoute.history.v1";
const HISTORY_MAX = 8;
const samePlace = (a, b) => a.name === b.name && Math.abs(a.lat - b.lat) < 1e-5 && Math.abs(a.lon - b.lon) < 1e-5;

function loadHistory() {
  try {
    const h = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    return Array.isArray(h) ? h.filter((p) => p && p.name && Number.isFinite(p.lat) && Number.isFinite(p.lon)) : [];
  } catch {
    return []; // 사생활 보호 모드 등에서는 저장소를 못 쓸 수 있다
  }
}

function saveHistory(h) {
  try { localStorage.setItem(HISTORY_KEY, JSON.stringify(h.slice(0, HISTORY_MAX))); } catch { /* 저장 못 해도 검색은 된다 */ }
}

function remember(p) {
  const { name, address = "", lat, lon } = p;
  saveHistory([{ name, address, lat, lon }, ...loadHistory().filter((x) => !samePlace(x, p))]);
}

// 현재 위치를 출발(또는 도착)지로. 최근 검색에는 남기지 않는다(장소가 아니라 그때의 위치라서).
function useHere(which, onDone) {
  const put = () => {
    const h = state.here;
    setPlace(which, { name: "현재 위치", address: "", lat: Math.round(h.lat * 1e6) / 1e6, lon: Math.round(h.lon * 1e6) / 1e6 });
    setMessage(`출발지를 현재 위치(정확도 ±${Math.round(h.acc)}m)로 정했습니다.`);
    onDone?.();
  };
  if (state.here && Date.now() - state.here.at < 60000) return put();
  setMessage("현재 위치를 찾는 중…");
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      state.here = { lat: pos.coords.latitude, lon: pos.coords.longitude, acc: pos.coords.accuracy || 0, at: Date.now() };
      drawMe();
      if (!state.result) mapTo(state.here.lat, state.here.lon, ME_ZOOM);
      put();
    },
    () => setMessage("현재 위치를 찾지 못했습니다. 위치 권한을 허용했는지 확인해 주세요.", true),
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
  );
}

function forget(p) {
  saveHistory(loadHistory().filter((x) => !samePlace(x, p)));
}

function bindSuggest(which) {
  const input = $(`#${which}`);
  const list = $(`#${which}-suggest`);
  let timer, items = [], active = -1, showingHistory = false;
  const close = () => { list.classList.remove("show"); active = -1; };
  const options = () => [...list.querySelectorAll("li[data-i]")];
  const choose = (i) => {
    const p = items[i];
    if (p.here) { useHere(which); return close(); }
    setPlace(which, p); remember(p); close();
  };
  const row = (p, i) => `<li data-i="${i}">${esc(p.name)}${p.address ? `<small>${esc(p.address)}</small>` : ""}</li>`;

  const showHistory = () => {
    const hist = loadHistory();
    // 출발지에는 맨 위에 '현재 위치'를 둔다 (위치를 쓸 수 있는 주소일 때만)
    const here = which === "start" && window.isSecureContext && "geolocation" in navigator
      ? [{ here: true, name: "현재 위치", address: state.here ? `GPS ±${Math.round(state.here.acc)}m` : "위치를 찾아 출발지로" }] : [];
    items = [...here, ...hist];
    showingHistory = true;
    active = -1;
    if (!items.length) return close();
    list.innerHTML =
      here.map((p) => `<li data-i="0" class="here">📍 ${esc(p.name)}<small>${esc(p.address)}</small></li>`).join("") +
      (hist.length ? `<li class="hist-head"><span>최근 검색</span><button type="button" class="hist-clear">전체 삭제</button></li>` : "") +
      items.map((p, i) => p.here ? "" : `<li data-i="${i}" class="hist">${esc(p.name)}${p.address ? `<small>${esc(p.address)}</small>` : ""}<button type="button" class="hist-del" data-del="${i}" aria-label="${esc(p.name)} 삭제">×</button></li>`).join("");
    list.classList.add("show");
  };

  input.addEventListener("focus", () => { if (!input.value.trim()) showHistory(); });
  input.addEventListener("input", () => {
    state[which] = null;
    clearTimeout(timer);
    const q = input.value.trim();
    if (!q) return showHistory();
    timer = setTimeout(async () => {
      let found;
      try {
        found = await api(`/api/poi?q=${encodeURIComponent(q)}`);
      } catch (e) {
        found = [];
        setMessage(e.message, true);
      }
      if (input.value.trim() !== q) return; // 그사이 입력이 바뀌었으면 버린다
      items = found;
      showingHistory = false;
      active = -1;
      list.innerHTML = items.map(row).join("");
      list.classList.toggle("show", items.length > 0);
    }, 250);
  });
  input.addEventListener("keydown", (e) => {
    if (!list.classList.contains("show")) return;
    const opts = options();
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && opts.length) {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + opts.length) % opts.length;
      opts.forEach((li, i) => li.classList.toggle("active", i === active));
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      choose(active);
    } else if (e.key === "Escape") close();
  });
  list.addEventListener("mousedown", (e) => {
    e.preventDefault(); // 입력칸 포커스를 유지해 목록이 닫히지 않게
    if (e.target.closest(".hist-clear")) {
      saveHistory([]);
      return close();
    }
    const del = e.target.closest(".hist-del");
    if (del) {
      forget(items[+del.dataset.del]);
      return showingHistory && showHistory();
    }
    const li = e.target.closest("li[data-i]");
    if (li) choose(+li.dataset.i);
  });
  input.addEventListener("blur", () => setTimeout(close, 150));
}

// ---------- 자주 가는 경로 (이 기기의 브라우저에만 저장) ----------
// 결과가 아니라 조건(출발·도착·차종)만 저장하고, 누르면 그때 다시 조회한다. 위험지수는 시간에 따라 바뀌기 때문이다.
const SAVED_KEY = "saferoute.saved.v1";
const SAVED_MAX = 10;
const placeOf = (p) => ({ name: p.name, address: p.address || "", lat: p.lat, lon: p.lon });

function loadSaved() {
  try {
    const s = JSON.parse(localStorage.getItem(SAVED_KEY) || "[]");
    return Array.isArray(s) ? s.filter((x) => x && x.name && x.start?.lat != null && x.end?.lat != null) : [];
  } catch {
    return [];
  }
}
function storeSaved(list) {
  try { localStorage.setItem(SAVED_KEY, JSON.stringify(list.slice(0, SAVED_MAX))); return true; } catch { return false; }
}

function renderSaved() {
  const list = loadSaved();
  const box = $("#saved");
  box.hidden = !list.length;
  box.innerHTML = list.length
    ? `<div class="saved-head"><span>자주 가는 경로</span><small>이 기기에만 저장</small></div>
       <div class="saved-list">${list.map((x, i) => `<span class="saved-chip"><button type="button" class="saved-go" data-i="${i}" title="${esc(x.start.name)} → ${esc(x.end.name)} · ${esc(x.vehicleLabel || "")}">${esc(x.name)}</button><button type="button" class="saved-del" data-i="${i}" aria-label="${esc(x.name)} 삭제">×</button></span>`).join("")}</div>`
    : "";
}

$("#saved").addEventListener("click", (e) => {
  const list = loadSaved();
  const del = e.target.closest(".saved-del");
  if (del) {
    list.splice(+del.dataset.i, 1);
    storeSaved(list);
    return renderSaved();
  }
  const go = e.target.closest(".saved-go");
  if (!go) return;
  const x = list[+go.dataset.i];
  setPlace("start", x.start);
  const submit = () => $("#form").requestSubmit();
  setPlace("end", x.end);
  if (state.status.vehicleTypes[x.vhctyCd]) {
    $("#vhcty").value = x.vhctyCd;
    fillVclass();
    if ([...$("#vclass").options].some((o) => o.value === x.vclass)) $("#vclass").value = x.vclass;
  }
  // '현재 위치'에서 출발하는 경로는 저장한 좌표가 아니라 그때 위치로 다시 찾는다
  if (x.startHere) return useHere("start", submit);
  submit();
});

$("#save-route").addEventListener("click", () => {
  if (!state.start || !state.end) return setMessage("저장하려면 출발지와 도착지를 검색 목록에서 골라 주세요.", true);
  const name = prompt("저장할 이름 (예: 출근, 본사 출장)", `${state.start.name.split(/[\[(]/)[0].trim()} → ${state.end.name.split(/[\[(]/)[0].trim()}`);
  if (name == null || !name.trim()) return;
  const item = {
    name: name.trim().slice(0, 30),
    start: placeOf(state.start),
    end: placeOf(state.end),
    vhctyCd: $("#vhcty").value,
    vclass: $("#vclass").value,
    startHere: state.start.name === "현재 위치",
    vehicleLabel: $("#vclass").selectedOptions[0]?.textContent || $("#vhcty").selectedOptions[0]?.textContent || "",
  };
  const same = (x) => samePlace(x.start, item.start) && samePlace(x.end, item.end) && x.vhctyCd === item.vhctyCd && x.vclass === item.vclass;
  const ok = storeSaved([item, ...loadSaved().filter((x) => !same(x) && x.name !== item.name)]);
  setMessage(ok ? `"${item.name}" 경로를 이 기기에 저장했습니다. 위쪽 목록에서 누르면 다시 비교합니다.` : "이 브라우저에서는 저장할 수 없습니다(사생활 보호 모드 등).", !ok);
  renderSaved();
});

$("#swap").addEventListener("click", () => {
  const s = state.start, e = state.end;
  setPlace("start", e);
  setPlace("end", s);
});

// 차종이 무엇을 바꿨는지: 통행료 종별, 화물차 경로 제원
function vehicleNote(res, r) {
  const v = res.vehicle;
  if (!v) return "";
  const fare = r.fare ? `통행료 ${r.fare.toLocaleString()}원은 ${esc(v.label)} 기준` : `${esc(v.label)} 기준`;
  const truck = v.truck ? ` · 높이·중량 제한을 피하는 TMAP 화물차 경로(${esc(v.truck)}). TMAP은 화물차 경로를 1개만 줍니다.` : "";
  return `<p class="note">차종: ${fare}${truck}</p>`;
}

// ---------- 비교 요청 ----------
$("#form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.start || !state.end) return setMessage("출발지와 도착지를 검색 목록에서 골라 주세요.", true);
  const btn = $("#go");
  btn.disabled = true;
  setMessage("경로 후보를 조회하는 중…");
  const body = JSON.stringify({ start: state.start, end: state.end, vhctyCd: $("#vhcty").value, vclass: $("#vclass").value });
  state.body = body;
  const token = ++state.token; // 이전 비교의 위험지수가 늦게 도착해도 덮어쓰지 않게
  try {
    state.result = await api("/api/compare", { method: "POST", headers: { "Content-Type": "application/json" }, body });
    const r = state.result;
    state.baseMessage = `${r.mode === "demo" ? "데모(가상) · " : ""}후보 ${r.routes.length}개 · 조회 ${fmtTime(r.queriedAt)}${r.cached ? " (5분 내 저장된 결과)" : ` · 경로 조회 ${(r.elapsedMs / 1000).toFixed(1)}초`}`;
    state.selected = null;
    state.userPicked = false;
    state.view = "auto"; // 새 비교는 내 위치 확대부터 (출발지에서 멀면 경로 전체)
    render();
    if (riskPending()) loadRisk(body, token);
    else setMessage(state.baseMessage);
  } catch (err) {
    setMessage(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

const riskPending = () => (state.result?.routes ?? []).some((r) => r.risk.pending);

// 경로·사고 이력을 먼저 보여준 뒤 위험지수를 받아 채운다
async function loadRisk(body, token) {
  const t0 = performance.now();
  setMessage(`${state.baseMessage} · 위험지수 받는 중…`);
  const tick = setInterval(() => {
    if (token === state.token) setMessage(`${state.baseMessage} · 위험지수 받는 중… ${Math.round((performance.now() - t0) / 1000)}초`);
  }, 1000);
  let res;
  try {
    res = await api("/api/risk", { method: "POST", headers: { "Content-Type": "application/json" }, body });
  } catch (err) {
    res = { routes: state.result.routes.map((r) => ({ id: r.id, risk: { available: false, reason: err.message }, reason: r.reason })) };
  } finally {
    clearInterval(tick);
  }
  if (token !== state.token) return;
  if (res.sources) state.result.sources = res.sources;
  for (const x of res.routes) {
    const r = state.result.routes.find((y) => y.id === x.id);
    if (r) Object.assign(r, { risk: x.risk, reason: x.reason });
  }
  setMessage(`${state.baseMessage}${res.riskElapsedMs != null ? ` · 위험지수 조회 ${(res.riskElapsedMs / 1000).toFixed(1)}초` : ""}`);
  if (!state.userPicked) state.selected = null; // 직접 고른 경로가 없으면 다시 정렬된 1위를 고른다
  render();
}

// ---------- 정렬 ----------
// 후보 안에서 시간과 위험지수를 0~1로 정규화. 균형 = 0.5×시간 + 0.5×위험.
function ranked() {
  const routes = state.result?.routes ?? [];
  const norm = (vals) => {
    const lo = Math.min(...vals), hi = Math.max(...vals);
    return vals.map((v) => (hi > lo ? (v - lo) / (hi - lo) : 0));
  };
  const risk = routes.map((r) => (r.risk.available ? r.risk.meanValue : null));
  const hasRisk = risk.every((v) => v !== null);
  const tN = norm(routes.map((r) => r.timeSec));
  const rN = hasRisk ? norm(risk) : routes.map(() => 0);
  const rows = routes.map((r, i) => ({ r, t: r.timeSec, risk: hasRisk ? risk[i] : 0, score: 0.5 * tN[i] + 0.5 * rN[i] }));
  const by = {
    time: (a, b) => a.t - b.t || a.risk - b.risk,
    balanced: (a, b) => a.score - b.score || a.t - b.t,
    safe: (a, b) => a.risk - b.risk || a.t - b.t,
  }[state.sort];
  return { rows: rows.sort(by), hasRisk };
}

document.querySelectorAll(".sort button").forEach((b) =>
  b.addEventListener("click", () => {
    state.sort = b.dataset.sort;
    document.querySelectorAll(".sort button").forEach((x) => {
      x.classList.toggle("on", x === b);
      x.setAttribute("aria-pressed", x === b); // 화면 낭독기에 지금 고른 정렬을 알린다
    });
    if (state.result) {
      state.selected = null;
      render();
    }
  })
);

// ---------- 렌더링 ----------
function gradeBar(risk) {
  if (!risk.available) return "";
  const total = Object.values(risk.gradeKm).reduce((a, b) => a + b, 0) || 1;
  return `<div class="bar" aria-label="등급별 구간 비율">${[1, 2, 3, 4]
    .map((g) => `<span style="width:${(risk.gradeKm[GRADE[g]] / total) * 100}%;background:${GRADE_COLOR[g]}" title="${GRADE[g]} ${risk.gradeKm[GRADE[g]]}km"></span>`)
    .join("")}</div>`;
}

function render() {
  if (typeof simStop === "function") { simStop(); $("#sim").hidden = true; document.body.classList.remove("driving"); } // 경로가 바뀌면 모의 주행은 끝낸다
  const { rows, hasRisk } = ranked();
  if (!state.selected && rows.length) state.selected = rows[0].r.id;
  $("#sortnote").textContent =
    !hasRisk && rows.length && state.sort !== "time"
      ? riskPending() ? "위험지수를 받는 중이라 우선 시간 기준으로 정렬했습니다. 받으면 다시 정렬합니다." : "위험지수가 없는 경로가 있어 시간 기준으로만 정렬했습니다."
      : "";

  $("#routes").innerHTML = rows
    .map(({ r }, i) => {
      const risk = r.risk;
      const riskHtml = risk.available
        ? `<span class="grade g${risk.meanGrade}">${risk.meanGradeLabel}</span> 위험지수 <b>${risk.meanValue}</b>`
        : risk.pending
          ? `<span class="grade na loading">조회 중</span> <span class="sub">공단 위험지수를 받는 중입니다</span>`
          : `<span class="grade na">확인 불가</span> <span class="sub">${esc(risk.reason)}</span>`;
      return `<li class="card ${r.id === state.selected ? "sel" : ""}" data-id="${r.id}" tabindex="0">
        <span class="rank">${i + 1}</span>
        <div class="chips">${r.labels.map((l) => `<span class="chip">${esc(labelText(l))}</span>`).join("")}</div>
        <div class="metrics"><span class="time">${fmtMin(r.timeSec)}</span>
          <span class="sub">${fmtKm(r.distanceM)}${r.fare ? ` · 통행료 ${r.fare.toLocaleString()}원` : ""}</span></div>
        <div class="risk-line">${riskHtml}</div>
        ${gradeBar(risk)}
        <div class="reason">${esc(r.reason)}${esc(gapShort(r))}</div>
      </li>`;
    })
    .join("");

  document.querySelectorAll(".card").forEach((c) => {
    const pick = () => { state.selected = c.dataset.id; state.userPicked = true; render(); };
    c.addEventListener("click", pick);
    c.addEventListener("keydown", (e) => { if (e.key === "Enter") pick(); });
  });

  drawMap();
  renderDetail();
  renderSummary();
}

// 다른 후보 경로를 누르면 그 경로를 고른다
mapOnRoute = (id) => { state.selected = id; state.userPicked = true; render(); };

function drawMap() {
  const res = state.result;
  if (!res) {
    ["routes", "sel", "risk", "acc"].forEach((s) => mapSet(s, []));
    mapMarkers("pins", []);
    return;
  }
  const sel = res.routes.find((r) => r.id === state.selected);
  mapSet("routes", res.routes.filter((r) => r !== sel).map((r) =>
    lineFeature(r.coords, { id: r.id, tip: `${r.labels.map(labelText).join(" · ")} · ${fmtMin(r.timeSec)} · 누르면 이 경로를 봅니다` })));
  if (!sel) return;
  const risky = sel.risk.available;
  mapSet("sel", [lineFeature(sel.coords, { kind: "halo" }), ...(risky ? [] : [lineFeature(sel.coords, { kind: "plain" })])]);
  mapSet("risk", risky ? sel.risk.segments.map((s) =>
    lineFeature(s.coords, { color: GRADE_COLOR[s.grade] || "#14382b", tip: `${GRADE[s.grade] || "-"} · 지수 ${s.value}` })) : []);
  mapSet("acc", sel.accidents.available ? sel.accidents.items.map((a) =>
    pointFeature(a.lon, a.lat, { dead: a.dead > 0, tip: `${a.date} ${a.time} · ${a.road} ${a.km}km · ${a.cause || "원인 미상"}${a.dead ? ` · 사망 ${a.dead}` : ""}` })) : []);
  mapMarkers("pins", [[res.start, "출발"], [res.end, "도착"]].map(([p, t]) => ({ lon: p.lon, lat: p.lat, el: pinElement(t), anchor: "bottom" })));
  map.resize(); // 창 크기가 바뀐 뒤에도 지도 크기를 다시 잰다
  $("#all-btn").hidden = false;
  if (keepMe()) mapTo(state.here.lat, state.here.lon, Math.max(map.getZoom(), ME_ZOOM));
  else fitRoutes();
}

function renderDetail() {
  const res = state.result;
  const r = res?.routes.find((x) => x.id === state.selected);
  if (!r) return;
  const risk = r.risk, acc = r.accidents;
  const demoTag = res.mode === "demo" ? ` <span class="badge demo">가상</span>` : "";

  const riskHtml = risk.available
    ? `<div class="kv">
        <div><b>${risk.meanValue}</b><span>평균 위험지수 (길이 가중)</span></div>
        <div><b>${risk.meanGradeLabel}</b><span>평균 등급</span></div>
        <div><b>${risk.highKm}km</b><span>심각·위험 구간</span></div>
        <div><b>${risk.coveredKm}km</b><span>지수 확인 구간 / ${fmtKm(r.distanceM)}</span></div>
      </div>
      <p class="note">등급별 길이: ${Object.entries(risk.gradeKm).map(([k, v]) => `${k} ${v}km`).join(" · ")} ${risk.highway?.applied
          ? ` · 고속도로 ${risk.highway.km}km는 TAAS 고속도로구간별 위험지수(링크 ${risk.highway.links.toLocaleString()}개, 약 200m 단위), 나머지는 세부링크 지수${risk.highway.staleHours >= 0.1 ? ` (TAAS 호출 한도로 일부 구간은 ${risk.highway.staleHours}시간 전 값)` : ""}`
          : ` · 조회 구간 ${risk.segmentCount}개(약 ${(risk.coveredKm / Math.max(risk.segmentCount, 1)).toFixed(1)}km 단위)${risk.highway?.limited ? " · 고속도로구간별 지수(약 200m)는 TAAS 하루 호출 한도에 걸려 받지 못해 세부링크 지수로 대신했습니다" : ""}`} · 차종 ${esc(state.status.vehicleTypes[res.vhctyCd])}(공단 차종별 지수) · 출처 ${esc(res.sources.risk)} · 조회 ${fmtTime(res.queriedAt)} (5분 단위 갱신)</p>`
    : risk.pending
      ? `<div class="unavailable loading">공단 위험지수를 받는 중입니다. 경로와 사고 이력은 먼저 보여드리고, 받는 대로 위험 구간 색과 정렬을 채웁니다.</div>`
      : `<div class="unavailable">${esc(risk.reason)}</div>`;
  // 위험 구간 안내가 빠지지 않도록 모의 주행·주행 안내는 위험지수를 받은 뒤 시작한다
  const waitRisk = risk.pending ? ` disabled title="위험지수를 받는 중입니다"` : "";

  let accHtml;
  if (!acc.available) {
    accHtml = `<div class="unavailable">${esc(acc.reason)}</div>`;
  } else if (!acc.total) {
    accHtml = `<div class="unavailable">이 경로의 고속도로 구간에서 CSV에 기록된 사고가 없습니다. 도로공사 관리 노선이 아닌 구간은 사고 CSV에 포함되지 않습니다.</div>`;
  } else {
    accHtml = `<p class="note">경로 위 노선: ${acc.spans.map((s) => `${esc(s.road)} ${s.fromKm}~${s.toKm}km (${s.travel})`).join(" · ")}</p>
      <p class="note">총 ${acc.total}건 · 사망 ${acc.dead} · 부상 ${acc.injured}${acc.total > acc.items.length ? ` · 최신 ${acc.items.length}건만 표시` : ""} · ${dirNote(acc.direction)}</p>
      <div class="table-wrap"><table>
        <thead><tr><th>일시</th><th>노선 · 이정</th><th>방향</th><th>원인</th><th>사망/부상</th><th></th></tr></thead>
        <tbody>${acc.items
          .map(
            (a, i) => `<tr class="acc" data-i="${i}">
              <td>${a.date} ${a.time}</td><td>${esc(a.road)} ${a.km}km</td><td>${esc(a.direction)}${a.sameDir == null && acc.direction?.applied ? ' <span class="muted" title="방향을 정하지 못해 남겨 둔 사고">?</span>' : ""}</td>
              <td>${esc(a.cause)}</td><td>${a.dead}/${a.injured}</td>
              <td><button class="wx-btn" data-i="${i}">날씨</button></td></tr>`
          )
          .join("")}</tbody></table></div>`;
  }

  $("#detail").innerHTML = `
    <div class="detail-head">
      <h2>${r.labels.map((l) => esc(labelText(l))).join(" · ")} — ${fmtMin(r.timeSec)}, ${fmtKm(r.distanceM)}${demoTag}</h2>
      <div class="detail-actions">
        <button id="sim-open" class="primary"${waitRisk}>▶ 모의 주행</button>
        <button id="drive-open" class="primary drive-btn"${waitRisk}>● 주행 안내</button>
      </div>
    </div>
    <p class="note">${esc(r.reason)}${r.roads.length ? ` · 주요 고속도로: ${r.roads.slice(0, 4).map((x) => `${esc(x.name)} ${x.km}km`).join(", ")}` : ""} · 경로 출처 ${esc(res.sources.routes)}</p>
    ${vehicleNote(res, r)}
    <h3>공단 도로위험지수</h3>${riskHtml}
    <h3>사고 이력${res.accidentPeriod ? ` · ${periodText(res.accidentPeriod)} 자료` : ""} · ${esc(res.sources.accidents)}</h3>${accHtml}
    ${gapHtml(r)}
    <p class="note">사고 이력은 차종을 나누지 않은 전체 사고입니다. 원본 CSV(한국도로공사 고속도로 교통사고 상세현황)에 사고 차종 항목이 없습니다.</p>
    <h3>시내·일반도로 사고다발지점 · 도로교통공단 TAAS</h3><div id="taas-box"></div>
    <h3>시간대별 과거 사고</h3><div id="time-pattern"></div>
    <h3>휴게소 · 졸음쉼터 계획</h3><div id="rest-plan"></div>`;
  if (res.mode === "live" && state.status.sources.taas) loadTaas(r);
  renderTaas(r);
  drawTaas(r);
  renderTimePattern(r);
  renderRestPlan(r);

  $("#sim-open").addEventListener("click", () => {
    simOpen(r);
    $("#sim").scrollIntoView({ block: "nearest" });
  });
  $("#drive-open").addEventListener("click", () => simOpen(r, "gps"));

  document.querySelectorAll("tr.acc").forEach((tr) =>
    tr.addEventListener("click", (e) => {
      const a = acc.items[+tr.dataset.i];
      if (e.target.closest(".wx-btn")) return showWeather(tr, a);
      mapTo(a.lat, a.lon, 14);
    })
  );
}

async function showWeather(tr, a) {
  const next = tr.nextElementSibling;
  if (next && next.classList.contains("wx")) return next.remove();
  const row = document.createElement("tr");
  row.className = "wx";
  row.innerHTML = `<td colspan="6">관측값 조회 중…</td>`;
  tr.after(row);
  try {
    const w = await api(`/api/weather?lat=${a.lat}&lon=${a.lon}&date=${a.date}&time=${encodeURIComponent(a.time)}`);
    const st = w.station;
    const skip = w.skipped?.length ? ` (더 가까운 ${w.skipped.map(esc).join("·")}는 그 시각 자료가 없음)` : "";
    const head = `사고 시각 인근 관측소 <b>${esc(st.name)}(${st.stnId})</b> · 사고 지점에서 직선 ${st.distanceKm}km${skip} · `;
    row.firstElementChild.innerHTML = w.available
      ? `${head}관측 ${esc(w.tm)} · ${Object.entries(w.values).filter(([, v]) => v !== "").map(([k, v]) => `${k} ${esc(v)}`).join(" · ")} <span class="note">(${esc(w.source)}, 현장 기상과 다를 수 있음)</span>`
      : `${head}${esc(w.reason)}`;
  } catch (err) {
    row.firstElementChild.textContent = err.message;
  }
}

bindSuggest("start");
bindSuggest("end");
renderSaved();
locateMe({ quiet: true }); // 위치 권한을 거부했거나 http 주소면 조용히 전국 지도로 둔다
loadStatus().catch((e) => setMessage(`서버 상태를 불러오지 못했습니다: ${e.message}`, true));

// 사고 CSV '방향'(행선지 지명)으로 진행 방향 사고만 골랐는지
function dirNote(d) {
  if (!d?.applied) return "방향 열은 CSV 원문이며 양방향을 모두 보여줍니다.";
  return `진행 방향 사고만 표시(반대 차로 ${d.opposite}건 제외${d.unknown ? `, 방향을 정하지 못한 ${d.unknown}건은 포함 ?` : ""})`;
}
