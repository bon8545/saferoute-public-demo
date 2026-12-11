"""설정: 프로젝트 루트의 .env 파일과 환경변수에서 키를 읽는다."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
PUBLIC_DEMO = os.getenv("SAFEROUTE_PUBLIC_DEMO", "").strip().lower() in ("1", "true", "yes")
_PUBLIC_DEMO_ENV_KEYS = (
    "TMAP_APP_KEY",
    "DATA_GO_KR_KEY",
    "TAAS_AUTH_KEY",
    "VWORLD_KEY",
    "AZURE_SPEECH_KEY",
    "KMA_AUTH_KEY",
    "TEST_USER",
    "TEST_PASS",
)


def _clear_public_demo_credentials() -> None:
    """Remove provider and test-login credentials inherited by the public demo process."""
    for key in _PUBLIC_DEMO_ENV_KEYS:
        os.environ.pop(key, None)


def _load_dotenv() -> None:
    if PUBLIC_DEMO:
        return
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


if PUBLIC_DEMO:
    _clear_public_demo_credentials()
else:
    _load_dotenv()

TMAP_APP_KEY = os.getenv("TMAP_APP_KEY", "")
# 공공데이터포털 키는 Decoding 키를 쓴다. Encoding 키(%2B 등)가 들어오면 한 번 풀어 이중 인코딩을 막는다.
_dgk = os.getenv("DATA_GO_KR_KEY", "")
DATA_GO_KR_KEY = unquote(_dgk) if "%" in _dgk else _dgk
# 도로교통공단 TAAS 교통사고정보 개방 시스템(opendata.koroad.or.kr) 인증키. 마이페이지에서 복사하면 %2B·%2F로 인코딩된 채라 한 번 푼다.
_taas = os.getenv("TAAS_AUTH_KEY", "")
TAAS_AUTH_KEY = unquote(_taas) if "%" in _taas else _taas
# 브이월드(국토교통부 공간정보 오픈플랫폼) 배경지도 키. 브라우저에 노출되지 않게 서버가 타일을 대신 받아 전달한다(/tiles/vworld).
VWORLD_KEY = os.getenv("VWORLD_KEY", "").strip()
# Microsoft Azure AI Speech(음성 서비스) 키와 지역 — 클라우드 안내 목소리(/api/tts). 무료 등급 F0로 만든다.
# 외부 테스트(임시 터널 주소)로 들어오는 사람에게 묻는 테스트용 아이디·비밀번호(HTTP 기본 인증).
# 내 PC(localhost)·같은 와이파이 접속에는 묻지 않는다. 비밀번호가 비어 있으면 외부 접속을 막는다.
TEST_USER = os.getenv("TEST_USER", "").strip()
TEST_PASS = os.getenv("TEST_PASS", "").strip()
_env_seen = [0.0]


def refresh_test_login() -> None:
    """.env가 바뀌었으면 테스트 아이디·비밀번호만 다시 읽는다(서버를 다시 켜지 않아도 바로 적용)."""
    global TEST_USER, TEST_PASS
    env = ROOT / ".env"
    try:
        mtime = env.stat().st_mtime
    except OSError:
        return
    if mtime == _env_seen[0]:
        return
    _env_seen[0] = mtime
    vals = {}
    for line in env.read_text(encoding="utf-8").splitlines():
        k, sep, v = line.strip().partition("=")
        if sep and k.strip() in ("TEST_USER", "TEST_PASS"):
            vals[k.strip()] = v.strip().strip('"').strip("'")
    TEST_USER, TEST_PASS = vals.get("TEST_USER", ""), vals.get("TEST_PASS", "")
AZURE_SPEECH_KEY = os.getenv("AZURE_SPEECH_KEY", "").strip()
AZURE_SPEECH_REGION = (os.getenv("AZURE_SPEECH_REGION", "").strip() or "koreacentral").lower()

ACCIDENT_CSV = Path(os.getenv("ACCIDENT_CSV", DATA_DIR / "accidents.csv"))
MILEPOST_CSV = Path(os.getenv("MILEPOST_CSV", DATA_DIR / "mileposts.csv"))
# 사고 CSV '방향' 지명의 좌표 (진행 방향 사고만 고르는 데 쓴다)
DIRECTION_PLACES_CSV = Path(os.getenv("DIRECTION_PLACES_CSV", DATA_DIR / "direction_places.csv"))
ASOS_STATIONS_CSV = DATA_DIR / "asos_stations.csv"
# 고정식·구간 단속카메라 (scripts/fetch_cameras.py로 반기마다 갱신)
CAMERA_CSV = Path(os.getenv("CAMERA_CSV", DATA_DIR / "cameras.csv"))
# 기상청 API허브 인증키 — 관측소 목록(scripts/fetch_asos_stations.py)을 새로 받을 때만 쓴다
KMA_AUTH_KEY = os.getenv("KMA_AUTH_KEY", "")

# TMAP 키가 없으면 전체를 데모(가상 데이터) 모드로 돌린다.
DEMO = PUBLIC_DEMO or os.getenv("SAFEROUTE_DEMO", "").lower() in ("1", "true", "yes") or not TMAP_APP_KEY
