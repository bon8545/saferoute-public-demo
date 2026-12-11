"""클라우드 안내 목소리 — Microsoft Azure AI Speech(무료 F0: 신경망 음성 월 50만 자).

브라우저 내장 목소리는 기기마다 다르고 Windows Chrome에서는 기계음(Heami)뿐이라,
서버가 안내 문장을 Azure에 보내 mp3로 받아 화면에 넘긴다. 키는 서버에만 두고 브라우저로 보내지 않는다.

- 같은 문장(목소리·빠르기 포함)은 data/cache/tts에 저장해 다시 쓴다 → 무료 한도를 아끼고 바로 재생된다.
- 한도 초과(429)·키 거부(401/403)면 한동안 Azure를 부르지 않고 실패를 돌려준다 → 화면이 기기 목소리로 바꿔 읽는다.
- 고화질(HD) 목소리는 무료 한도에 들어가지 않아 목록에서 뺀다.
"""
from __future__ import annotations

import hashlib
import re
import time
from xml.sax.saxutils import escape

import httpx

from . import config

TTS_DIR = config.CACHE_DIR / "tts"
VOICE_RE = re.compile(r"^ko-KR-[A-Za-z]+Neural$")
MAX_CHARS = 300
RATES = {"0.9": "-10%", "1": "+0%", "1.15": "+15%"}
CACHE_DAYS = 90
BLOCK_S = 600  # 한도·키 오류 뒤 Azure를 쉬는 시간
VOICES_TTL = 86400
OUTPUT = "audio-24khz-48kbitrate-mono-mp3"

# 목록 API가 안 될 때 쓰는 기본 목록(2026-11 기준 ko-KR 일반 신경망 목소리)
FALLBACK = [
    ("ko-KR-SunHiNeural", "선히", "Female"), ("ko-KR-InJoonNeural", "인준", "Male"),
    ("ko-KR-HyunsuMultilingualNeural", "현수", "Male"), ("ko-KR-JiMinNeural", "지민", "Female"),
    ("ko-KR-BongJinNeural", "봉진", "Male"), ("ko-KR-GookMinNeural", "국민", "Male"),
    ("ko-KR-SeoHyeonNeural", "서현", "Female"), ("ko-KR-SoonBokNeural", "순복", "Female"),
    ("ko-KR-YuJinNeural", "유진", "Female"),
]

_blocked_until = 0.0
_voices: tuple[float, list[dict]] | None = None


class TtsError(Exception):
    """Azure에서 음성을 받지 못함(화면은 기기 목소리로 대신 읽는다)."""


def available() -> bool:
    return bool(config.AZURE_SPEECH_KEY) and time.time() >= _blocked_until


def _base() -> str:
    return f"https://{config.AZURE_SPEECH_REGION}.tts.speech.microsoft.com"


def _headers() -> dict:
    return {"Ocp-Apim-Subscription-Key": config.AZURE_SPEECH_KEY, "User-Agent": "SafeRoute"}


def _voice(short: str, local: str, gender: str) -> dict:
    if "Multilingual" in short:  # 이름이 영어로 오는 다국어 목소리
        local = local.replace("Multilingual", "").strip()
        local = {"Hyunsu": "현수"}.get(local, local) + "(다국어)"
    return {"id": short, "name": local, "gender": "여" if gender == "Female" else "남"}


async def voices(client: httpx.AsyncClient) -> list[dict]:
    """무료로 쓸 수 있는 한국어 신경망 목소리 목록(하루 저장)."""
    global _voices
    if not config.AZURE_SPEECH_KEY:
        return []
    if _voices and time.time() - _voices[0] < VOICES_TTL:
        return _voices[1]
    try:
        r = await client.get(f"{_base()}/cognitiveservices/voices/list", headers=_headers(), timeout=10)
        r.raise_for_status()
        out = [_voice(v["ShortName"], v.get("LocalName") or v["ShortName"], v.get("Gender", ""))
               for v in r.json()
               if v.get("Locale") == "ko-KR" and VOICE_RE.match(v.get("ShortName", ""))]
    except (httpx.HTTPError, ValueError, KeyError):
        out = []
    if not out:  # 목록을 못 받으면 기본 목록으로(합성은 따로 시도)
        return [_voice(*v) for v in FALLBACK]
    _voices = (time.time(), out)
    return out


def ssml(text: str, voice: str, rate: str) -> str:
    return (f"<speak version='1.0' xml:lang='ko-KR'><voice name='{voice}'>"
            f"<prosody rate='{RATES[rate]}'>{escape(text)}</prosody></voice></speak>")


def cache_path(text: str, voice: str, rate: str):
    key = hashlib.sha1(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()
    return TTS_DIR / key[:2] / f"{key}.mp3"


def check(text: str, voice: str, rate: str) -> str:
    """요청 검사. 문제가 있으면 ValueError."""
    text = " ".join((text or "").split())
    if not text or len(text) > MAX_CHARS:
        raise ValueError("문장이 비었거나 너무 깁니다.")
    if not VOICE_RE.match(voice or ""):
        raise ValueError("알 수 없는 목소리입니다.")
    if rate not in RATES:
        raise ValueError("빠르기는 0.9·1·1.15 중 하나입니다.")
    return text


async def speak(client: httpx.AsyncClient, text: str, voice: str, rate: str) -> bytes:
    """문장을 mp3로. 저장해 둔 게 있으면 Azure를 부르지 않는다."""
    global _blocked_until
    text = check(text, voice, rate)
    path = cache_path(text, voice, rate)
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_DAYS * 86400:
        return path.read_bytes()
    if not config.AZURE_SPEECH_KEY:
        raise TtsError("Azure 음성 키가 없습니다.")
    if time.time() < _blocked_until:
        raise TtsError("Azure 음성을 잠시 쉬는 중입니다(한도 또는 키 오류).")
    headers = {**_headers(), "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": OUTPUT}
    try:
        r = await client.post(f"{_base()}/cognitiveservices/v1", headers=headers,
                              content=ssml(text, voice, rate).encode("utf-8"), timeout=10)
    except httpx.HTTPError as e:
        raise TtsError(f"Azure 음성 연결 실패: {type(e).__name__}") from e
    if r.status_code in (401, 403, 429):
        _blocked_until = time.time() + BLOCK_S
        raise TtsError(f"Azure 음성 거부({r.status_code}) — {BLOCK_S // 60}분 동안 기기 목소리로 안내합니다.")
    if r.status_code != 200 or not r.content:
        raise TtsError(f"Azure 음성 오류({r.status_code})")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    return r.content
