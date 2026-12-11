// SafeRoute.AI 안내 목소리 — 고르기 창과 실제 재생을 맡는다(sim.js의 speak()가 voiceSay()를 부른다).
// 목소리는 두 가지 중에서 고른다.
//   클라우드 목소리: 서버가 Microsoft Azure AI Speech로 만든 mp3(/api/tts). 어느 기기에서나 같은 자연스러운 목소리.
//                   서버 .env에 AZURE_SPEECH_KEY가 있을 때만 나온다. 실패하면 그 문장은 기기 목소리로 대신 읽는다.
//   이 기기 목소리: 브라우저 내장 음성 합성(Web Speech API). 기기·브라우저마다 다르다.
//                   Edge의 'SunHi·InJoon (Natural)'은 자연스럽고, Windows 기본 'Heami'는 기계음에 가깝다.
// 고른 목소리와 빠르기는 이 기기 브라우저에만 저장한다(localStorage).
const VOICE_KEY = "saferoute.voice.v1";
const VOICE_SAMPLE = "500미터 앞, 위험 구간입니다. 최근 사고는 작년 3월, 과속이었습니다. 속도를 줄여 주세요.";
const VOICE_RATES = [[0.9, "느리게"], [1, "보통"], [1.15, "빠르게"]];
const voiceOk = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
const VOICE_TIER_TEXT = { 3: "자연스러움", 2: "보통", 1: "기계음" };
// 클라우드 목소리 상태: 목록, 쓸 수 있는지, 실패 뒤 쉬는 시각
const voiceCloud = { voices: [], ok: false, loaded: false, pauseUntil: 0 };
const VOICE_CLOUD_PAUSE_MS = 60000;
const VOICE_SILENT = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=";

function voiceSaved() {
  try { return JSON.parse(localStorage.getItem(VOICE_KEY)) || {}; } catch { return {}; }
}
function voiceSave(v) {
  try { localStorage.setItem(VOICE_KEY, JSON.stringify({ ...voiceSaved(), ...v })); } catch { /* 저장 못 해도 이번 화면에서는 쓴다 */ }
}
const voiceRate = () => voiceSaved().rate || 1;

// ---------- 이 기기 목소리 ----------
// 3 자연스러움 · 2 보통 · 1 기계음
function voiceTier(v) {
  const n = v.name || "";
  if (/Natural|Neural|Premium|Enhanced|향상/i.test(n)) return 3;
  if (/Google|Samsung|Siri|Yuna|유나/i.test(n) || !v.localService) return 2;
  return 1;
}

function voiceList() {
  if (!voiceOk) return [];
  return speechSynthesis.getVoices()
    .filter((v) => v.lang && v.lang.replace("_", "-").toLowerCase().startsWith("ko"))
    .sort((a, b) => voiceTier(b) - voiceTier(a) || a.name.localeCompare(b.name));
}

// 저장한 기기 목소리가 있으면 그것, 없으면 가장 자연스러운 기기 목소리
function voicePick() {
  const list = voiceList();
  const name = voiceSaved().name;
  return list.find((v) => v.name === name) || list[0] || null;
}

function voiceUtter(text, v = voicePick()) {
  const u = new SpeechSynthesisUtterance(text);
  u.lang = "ko-KR";
  u.rate = voiceRate();
  if (v) u.voice = v;
  return u;
}

// "Microsoft SunHi Online (Natural) - Korean (Korea)" → "SunHi"
function voiceShort(v) {
  const n = v.name.replace(/\s*-\s*Korean.*$/i, "").replace(/\((Natural|Neural)\)/i, "").replace(/\bOnline\b/i, "")
    .replace(/^Microsoft\s+/i, "").replace(/\s+Desktop$/i, "").trim();
  return n || v.name;
}

function deviceSay(text, v) {
  if (!voiceOk) return;
  // 배속이 빠르면 안내가 밀리므로, 기다리는 안내는 버리고 최신 안내만 남긴다
  if (speechSynthesis.pending) speechSynthesis.cancel();
  speechSynthesis.speak(voiceUtter(text, v));
}

// ---------- 클라우드 목소리 ----------
async function voiceLoadCloud() {
  try {
    const r = await fetch("/api/tts/voices");
    const j = await r.json();
    voiceCloud.voices = j.voices || [];
    voiceCloud.ok = !!j.available && voiceCloud.voices.length > 0;
  } catch { voiceCloud.ok = false; }
  voiceCloud.loaded = true;
  if (document.getElementById("voice-dlg")?.open) voiceRender();
}

// 지금 쓸 클라우드 목소리 id(쓰지 않으면 null). 고른 적이 없으면 클라우드 첫 목소리(선히)를 기본으로 쓴다.
function voiceCloudPick() {
  const s = voiceSaved();
  if (!voiceCloud.ok || s.kind === "device") return null;
  return voiceCloud.voices.find((v) => v.id === s.cloud)?.id || voiceCloud.voices[0].id;
}

const voiceAudio = new Audio();
let voiceNow = null; // 재생 중인 문장의 끝내기 함수
let voiceWait = null; // 재생이 끝나길 기다리는 최신 문장 하나

const VOICE_START_MS = 8000; // 이 안에 소리가 나기 시작하지 않으면 기기 목소리로 대신 읽는다
const VOICE_SLACK_MS = 3000; // 재생 길이 + 이만큼 지나도 '끝남' 신호가 없으면 끝난 것으로 본다

function cloudPlay(text, id) {
  let done, timer, playing = false;
  return new Promise((resolve, reject) => {
    const q = new URLSearchParams({ text, voice: id, rate: String(voiceRate()) });
    voiceNow = done = resolve;
    // 휴대폰에서 재생이 끊기면 ended 신호가 오지 않아, 뒤의 안내가 영영 기다릴 수 있다 → 시간 제한을 둔다
    timer = setTimeout(() => reject(new Error("tts-start-timeout")), VOICE_START_MS);
    voiceAudio.onplaying = () => {
      playing = true;
      clearTimeout(timer);
      const left = Number.isFinite(voiceAudio.duration) ? (voiceAudio.duration - voiceAudio.currentTime) * 1000 : 15000;
      timer = setTimeout(resolve, left + VOICE_SLACK_MS);
    };
    // 다른 앱 소리·통화 등으로 멈춤 → 다음 안내로. 이 문장이 재생되기 전의 pause(앞 문장 src를 바꿀 때 생김)는 무시한다
    voiceAudio.onpause = () => { if (playing && !voiceAudio.ended) resolve(); };
    voiceAudio.onended = () => resolve();
    voiceAudio.onerror = () => reject(new Error("tts"));
    voiceAudio.src = `/api/tts?${q}`;
    voiceAudio.play().catch(reject);
  }).finally(() => {
    clearTimeout(timer);
    if (voiceNow === done) voiceNow = null;
  });
}

async function cloudSay(text, id) {
  if (voiceNow) { voiceWait = text; return; } // 읽는 중이면 최신 안내 하나만 기다리게 한다
  try {
    await cloudPlay(text, id);
  } catch {
    voiceCloud.pauseUntil = Date.now() + VOICE_CLOUD_PAUSE_MS; // 한동안 기기 목소리로
    deviceSay(text);
  }
  if (voiceWait) { const t = voiceWait; voiceWait = null; voiceSay(t); }
}

// ---------- 주행 안내에서 부르는 함수 ----------
function voiceSay(text) {
  const id = voiceCloudPick();
  if (id && Date.now() >= voiceCloud.pauseUntil) cloudSay(text, id);
  else deviceSay(text);
}

function voiceStop() {
  voiceWait = null;
  voiceAudio.pause();
  if (voiceNow) voiceNow();
  if (voiceOk) speechSynthesis.cancel();
}

// ---------- 고르기 창 ----------
function voiceRender() {
  const dlg = document.getElementById("voice-dlg");
  const list = voiceList();
  const cloudId = voiceCloudPick();
  const cur = cloudId ? null : voicePick();
  const rate = voiceRate();
  const hasNatural = list.some((v) => voiceTier(v) === 3);
  const opt = (value, checked, name, tag, tier, label) => `
    <label class="voice-opt">
      <input type="radio" name="voice" value="${value}" ${checked ? "checked" : ""}>
      <span class="voice-name">${name}</span>
      <span class="voice-tier t${tier}">${tag}</span>
      <button type="button" class="voice-play" data-v="${value}" aria-label="${label} 들어보기">▶</button>
    </label>`;
  const cloudNote = voiceCloud.ok ? ""
    : voiceCloud.loaded && voiceCloud.voices.length ? "클라우드 목소리를 잠시 쓸 수 없습니다(무료 한도 또는 키 오류). 이 기기 목소리로 안내합니다."
    : "클라우드 목소리는 서버 .env에 Azure 음성 키(AZURE_SPEECH_KEY)를 넣으면 나옵니다.";
  dlg.innerHTML = `
    <div class="faq-head"><h2>안내 목소리</h2>
      <button type="button" class="faq-x" id="voice-close" aria-label="닫기">✕</button></div>
    <div class="faq-body voice-body">
      ${voiceCloud.ok ? `<fieldset class="voice-list"><legend>클라우드 목소리 <span class="voice-sub">Microsoft Azure · 어느 기기에서나 같은 목소리</span></legend>
        ${voiceCloud.voices.map((v) => opt(`cloud:${v.id}`, v.id === cloudId, v.name, v.gender, 3, v.name)).join("")}</fieldset>` : ""}
      ${list.length ? `<fieldset class="voice-list"><legend>이 기기 목소리 <span class="voice-sub">브라우저 내장</span></legend>
        ${list.map((v, i) => opt(`device:${i}`, v === cur, voiceShort(v), VOICE_TIER_TEXT[voiceTier(v)], voiceTier(v), voiceShort(v))).join("")}</fieldset>`
        : voiceCloud.ok ? "" : `<p>이 브라우저에서 한국어 목소리를 찾지 못했습니다. 잠시 뒤 다시 열어 보세요.</p>`}
      <fieldset class="voice-rate"><legend>빠르기</legend>
        <div class="seg">${VOICE_RATES.map(([r, t]) => `<button type="button" data-rate="${r}" aria-pressed="${r === rate}">${t}</button>`).join("")}</div>
      </fieldset>
      <button type="button" class="primary voice-try" id="voice-try">선택한 목소리로 들어보기</button>
      <p class="voice-note">${cloudNote ? `${cloudNote} ` : ""}${voiceCloud.ok || hasNatural ? ""
        : "<b>더 자연스러운 기기 목소리</b>는 Microsoft Edge 브라우저에서 'SunHi', 'InJoon' 같은 '자연스러움' 목소리로 고를 수 있습니다. "}
        고른 목소리는 이 기기에만 저장됩니다.</p>
    </div>`;

  // value("cloud:id" | "device:i")를 읽어 바로 들려준다
  const say = (value) => {
    voiceStop();
    const [kind, key] = value.split(":");
    if (kind === "cloud") cloudPlay(VOICE_SAMPLE, key).catch(() => deviceSay(VOICE_SAMPLE));
    else deviceSay(VOICE_SAMPLE, list[+key]);
  };
  const current = () => dlg.querySelector('input[name="voice"]:checked')?.value;
  dlg.querySelectorAll('input[name="voice"]').forEach((el) => el.addEventListener("change", () => {
    const [kind, key] = el.value.split(":");
    voiceSave(kind === "cloud" ? { kind, cloud: key } : { kind, name: list[+key].name });
    say(el.value);
  }));
  dlg.querySelectorAll(".voice-play").forEach((b) => b.addEventListener("click", (e) => {
    e.preventDefault(); // 라벨 안 버튼이라 라디오가 같이 눌리지 않게
    say(b.dataset.v);
  }));
  dlg.querySelectorAll("[data-rate]").forEach((b) => b.addEventListener("click", () => {
    voiceSave({ rate: +b.dataset.rate });
    dlg.querySelectorAll("[data-rate]").forEach((x) => x.setAttribute("aria-pressed", x === b));
    if (current()) say(current());
  }));
  dlg.querySelector("#voice-try").addEventListener("click", () => current() && say(current()));
  dlg.querySelector("#voice-close").addEventListener("click", () => dlg.close());
}

function voiceOpen() {
  const dlg = document.getElementById("voice-dlg");
  if (!dlg) return;
  voiceRender();
  dlg.showModal ? dlg.showModal() : dlg.setAttribute("open", "");
}

if (voiceOk) {
  // 기기 목소리 목록은 늦게 도착한다(특히 Chrome·Edge). 창이 열려 있으면 다시 그린다.
  speechSynthesis.addEventListener?.("voiceschanged", () => {
    if (document.getElementById("voice-dlg")?.open) voiceRender();
  });
  speechSynthesis.getVoices();
}
voiceLoadCloud();
document.addEventListener("DOMContentLoaded", () => {
  const dlg = document.getElementById("voice-dlg");
  if (!dlg) return;
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener("close", voiceStop);
});
// 휴대폰 브라우저는 사용자가 한 번 누르기 전에는 소리를 못 낸다 → 첫 터치 때 소리 없는 파일로 재생을 열어 둔다
document.addEventListener("pointerdown", () => {
  if (voiceNow) return;
  voiceAudio.src = VOICE_SILENT;
  voiceAudio.play().catch(() => {});
}, { once: true, capture: true });
// 모의 주행 패널은 나중에 그려지므로, 목소리 버튼은 위임으로 받는다
document.addEventListener("click", (e) => { if (e.target.closest?.(".voice-open")) voiceOpen(); });
