"""SafeRoute.AI 안심경로 비교 — API 서버와 정적 화면."""
from __future__ import annotations

import asyncio
import base64
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import accidents, asos, cameras, config, demo, geo, hwrisk, koroad, rests, taas, tmap, tts, vehicle

_client: httpx.AsyncClient | None = None
_cache: dict = {}
CACHE_TTL = 300  # 위험지수가 5분 단위로 갱신되므로 같은 요청은 5분 동안 재사용


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 외부 API 연결은 서버 이벤트 루프와 수명을 같이한다
    global _client
    _client = httpx.AsyncClient(timeout=20)
    yield
    await _client.aclose()
    _client = None


app = FastAPI(title="SafeRoute.AI", lifespan=lifespan)
STATIC = config.ROOT / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# 인증 없이 열어 두는 파일: 홈 화면 설치 정보와 아이콘(브라우저가 인증 없이 받아 간다)
AUTH_FREE = ("/static/manifest.webmanifest", "/static/icons/")


def is_external(request: Request) -> bool:
    """Cloudflare 임시 터널을 거쳐 들어온 요청인가(터널은 cf- 머리글을 붙인다)."""
    h = request.headers
    host = h.get("host", "").split(":")[0].lower()
    return bool(h.get("cf-connecting-ip") or h.get("cf-ray")) or host.endswith(".trycloudflare.com")


def auth_ok(header: str) -> bool:
    if not (config.TEST_USER and config.TEST_PASS) or not header.lower().startswith("basic "):
        return False
    try:
        user, _, pw = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(user, config.TEST_USER) & secrets.compare_digest(pw, config.TEST_PASS)


@app.middleware("http")
async def test_auth(request: Request, call_next):
    """외부 테스트 주소로 들어온 요청만 테스트용 아이디·비밀번호를 묻는다."""
    if is_external(request) and not request.url.path.startswith(AUTH_FREE):
        if not (config.PUBLIC_DEMO and config.DEMO):
            config.refresh_test_login()
            if not (config.TEST_USER and config.TEST_PASS):
                return Response("외부 테스트 인증이 설정되지 않아 접속할 수 없습니다.", status_code=503,
                                media_type="text/plain; charset=utf-8")
            if not auth_ok(request.headers.get("authorization", "")):
                return Response("테스트용 아이디와 비밀번호가 필요합니다.", status_code=401, media_type="text/plain; charset=utf-8",
                                headers={"WWW-Authenticate": 'Basic realm="SafeRoute test", charset="UTF-8"'})
    return await call_next(request)


def client() -> httpx.AsyncClient:
    if _client is None:
        raise RuntimeError("HTTP 클라이언트가 준비되지 않았습니다 (서버 시작 전 호출).")
    return _client


# ---------- CSV 로딩 (파일이 바뀌면 다시 읽음) ----------

_csv_cache: dict[Path, tuple[float, object]] = {}


def _load(path: Path, loader):
    if not path.exists():
        return None
    mtime = path.stat().st_mtime
    hit = _csv_cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    obj = loader(path)
    _csv_cache[path] = (mtime, obj)
    return obj


def csv_paths() -> tuple[Path, Path]:
    if config.DEMO:
        demo.ensure_sample_csv()
        return demo.ACCIDENT_CSV, demo.MILEPOST_CSV
    return config.ACCIDENT_CSV, config.MILEPOST_CSV


# ---------- API ----------


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/sw.js")
def service_worker():
    # 서비스 워커는 사이트 전체를 다루려면 루트 경로에서 내려줘야 한다
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


# 브이월드 배경지도 타일 중계: 키를 브라우저에 내보내지 않고, 받은 타일은 30일 동안 파일로 둔다(같은 타일을 다시 묻지 않게).
VWORLD_LAYERS = {"white": "png", "Base": "png", "midnight": "png", "Satellite": "jpeg", "Hybrid": "png"}
TILE_DIR = config.DATA_DIR / "cache" / "vworld"
TILE_TTL = 30 * 24 * 3600


@app.get("/tiles/vworld/{layer}/{z}/{y}/{x}")
async def vworld_tile(layer: str, z: int, y: int, x: str):
    ext = VWORLD_LAYERS.get(layer)
    x = x.split(".")[0]
    if not ext or not config.VWORLD_KEY or not x.isdigit() or not (6 <= z <= 19):
        raise HTTPException(404, "타일이 없습니다.")
    media = f"image/{ext}"
    headers = {"Cache-Control": "public, max-age=604800"}
    path = TILE_DIR / layer / str(z) / str(y) / f"{x}.{ext}"
    if path.exists() and time.time() - path.stat().st_mtime < TILE_TTL:
        return Response(path.read_bytes(), media_type=media, headers=headers)
    try:
        r = await client().get(f"https://api.vworld.kr/req/wmts/1.0.0/{config.VWORLD_KEY}/{layer}/{z}/{y}/{x}.{ext}", timeout=15)
    except httpx.HTTPError:
        raise HTTPException(502, "브이월드 타일을 받지 못했습니다.")
    if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
        raise HTTPException(404 if r.status_code == 404 else 502, "브이월드 타일을 받지 못했습니다.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    except OSError:
        pass
    return Response(r.content, media_type=media, headers=headers)


@app.get("/api/tts/voices")
async def tts_voices():
    """클라우드 안내 목소리 목록. 키가 없으면 빈 목록(화면은 기기 목소리만 보여 준다)."""
    return {"available": tts.available(), "voices": await tts.voices(client()) if config.AZURE_SPEECH_KEY else []}


@app.get("/api/tts")
async def tts_speak(text: str = Query(..., max_length=600), voice: str = "ko-KR-SunHiNeural", rate: str = "1"):
    """안내 문장 한 개를 mp3로. 실패하면 503 → 화면이 기기 목소리로 대신 읽는다."""
    try:
        audio = await tts.speak(client() if config.AZURE_SPEECH_KEY else None, text, voice, rate)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except tts.TtsError as e:
        raise HTTPException(503, str(e)) from e
    return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/status")
def status():
    acc_path, mp_path = csv_paths()
    return {
        "mode": "demo" if config.DEMO else "live",
        "publicDemo": config.PUBLIC_DEMO,
        "sources": {
            "tmap": bool(config.TMAP_APP_KEY) and not config.DEMO,
            "koroad": bool(config.DATA_GO_KR_KEY) and not config.DEMO,
            "asos": bool(config.DATA_GO_KR_KEY) and not config.DEMO,
            "taas": bool(config.TAAS_AUTH_KEY) and not config.DEMO,
            "vworld": bool(config.VWORLD_KEY),
            "tts": bool(config.AZURE_SPEECH_KEY),
            "accidentCsv": acc_path.name if acc_path.exists() else None,
            "milepostCsv": mp_path.name if mp_path.exists() else None,
        },
        "vehicleTypes": koroad.VEHICLE_TYPES,
        "vehicleClasses": {k: [{"id": c["id"], "label": c["label"]} for c in v] for k, v in vehicle.CLASSES.items()},
        "demoStart": demo.START if config.DEMO else None,
        "demoEnd": demo.END if config.DEMO else None,
    }


@app.get("/api/poi")
async def poi(q: str = Query(min_length=1)):
    if config.DEMO:
        return [p for p in demo.POIS if q.replace(" ", "") in p["name"].replace(" ", "")] or demo.POIS
    try:
        return await tmap.search_poi(client(), q)
    except (tmap.TmapError, httpx.HTTPError) as e:
        raise HTTPException(502, str(e))


class Place(BaseModel):
    name: str = ""
    lat: float
    lon: float


class CompareReq(BaseModel):
    start: Place
    end: Place
    vhctyCd: str = "01"
    vclass: str = ""  # 통행료 종별·화물차 제원 (app/vehicle.py). 비면 그 차종의 기본값
    single: bool = False  # 주행 중 경로 이탈: TMAP 추천 1개만 받아 위험지수 호출을 줄인다


class RestReq(CompareReq):
    routeId: str


def _key(req: CompareReq) -> tuple:
    if req.vhctyCd not in koroad.VEHICLE_TYPES:
        raise HTTPException(400, "차종코드는 01~04 중 하나입니다.")
    req.vclass = vehicle.get(req.vhctyCd, req.vclass)["id"]
    return (round(req.start.lat, 5), round(req.start.lon, 5), round(req.end.lat, 5), round(req.end.lon, 5), req.vhctyCd, req.vclass, req.single)


def _risk_summary(segs: list[dict], highway: dict | None = None) -> dict:
    summary = koroad.summarize(segs)
    # max: 같은 등급 링크를 이어 붙인 구간의 최고 지수 (위험 구간 안내의 '최고 지수')
    summary["segments"] = [{"coords": geo.thin(s["coords"], 8), "grade": s["grade"], "value": s["value"], "max": s.get("maxValue", s["value"])} for s in segs]
    if highway is not None:
        summary["highway"] = highway
    return summary


RISK_PENDING = {"available": False, "pending": True, "reason": "위험지수를 조회하는 중입니다."}


@app.post("/api/compare")
async def compare(req: CompareReq):
    """경로 후보와 사고 이력을 바로 돌려준다. 위험지수는 느리므로 /api/risk로 따로 받는다 (실데이터 모드)."""
    key = _key(req)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return {**hit[1], "cached": True}

    t0 = time.time()
    vclass = vehicle.get(req.vhctyCd, req.vclass)
    queried_at = datetime.now().astimezone().isoformat(timespec="seconds")
    if config.DEMO:
        routes = demo.routes()[:1] if req.single else demo.routes()
    else:
        try:
            routes = await tmap.candidate_routes(client(), req.start.model_dump(), req.end.model_dump(), vclass, req.single)
        except (tmap.TmapError, httpx.HTTPError) as e:
            raise HTTPException(502, f"경로 후보를 받지 못했습니다: {e}")

    acc_path, mp_path = csv_paths()
    acc_err = None
    try:
        acc = _load(acc_path, accidents.load_accidents)
        mp = _load(mp_path, accidents.load_mileposts)
    except ValueError as e:
        acc, mp, acc_err = None, None, str(e)
    try:
        places = _load(config.DIRECTION_PLACES_CSV, accidents.load_places)
    except (ValueError, KeyError):
        places = None  # 지명 표가 없거나 깨지면 예전처럼 양방향을 모두 보여준다

    try:
        cams = _load(config.CAMERA_CSV, cameras.load_cameras)
    except (ValueError, KeyError, OSError):
        cams = None

    # 데모·키 없음은 바로 끝나므로 함께 돌려주고, 실제 위험지수 조회만 뒤로 미룬다
    if config.DEMO:
        risks = [_risk_summary(demo.risk_segments(i, r["coords"])) for i, r in enumerate(routes)]
    elif not config.DATA_GO_KR_KEY:
        risks = [{"available": False, "reason": "공공데이터포털 키(DATA_GO_KR_KEY)가 없어 위험지수를 조회하지 않았습니다."}] * len(routes)
    else:
        risks = [dict(RISK_PENDING) for _ in routes]

    out_routes = []
    for i, (r, risk) in enumerate(zip(routes, risks)):
        if acc is None:
            acc_info = {"available": False, "reason": acc_err or f"사고 CSV({acc_path.name})가 없습니다."}
        else:
            idx = geo.PolylineIndex(r["coords"])
            if mp is None and not acc.has_coords:
                acc_info = {"available": False, "reason": f"이정 좌표 CSV({mp_path.name})가 없어 사고 위치를 경로에 붙일 수 없습니다."}
            else:
                acc_info = accidents.match(idx, acc, mp, [x["name"] for x in r["roads"]], places)
                # 사고 자료가 없는 고속도로 구간(민자고속도로 등): 공단 위험지수로만 판단하도록 화면에 알린다
                acc_info["gaps"] = accidents.uncovered(r.get("roadSpans", []), acc_info.pop("covered", None))
        if cams is None:
            cam_info = {"available": False, "reason": f"단속카메라 자료({config.CAMERA_CSV.name})가 없습니다."}
        else:
            cam_info = cameras.along_route(cams, geo.PolylineIndex(r["coords"]))
        out_routes.append(
            {
                "id": f"r{i}",
                "labels": r["labels"],
                "timeSec": r["timeSec"],
                "distanceM": r["distanceM"],
                "fare": r["fare"],
                "roads": r["roads"],
                # 주행 지도에서 가까이 보므로 굽은 길이 깎이지 않게 촘촘히 보낸다 (TMAP 원본도 직선 구간은 성기다)
                "coords": geo.thin(r["coords"], 8),
                "turns": r.get("turns", []),
                "profile": r.get("profile", []),
                "risk": risk,
                "accidents": acc_info,
                "cameras": cam_info,
                "reason": _reason(risk, acc_info),
            }
        )

    result = {
        "mode": "demo" if config.DEMO else "live",
        "queriedAt": queried_at,
        "elapsedMs": int((time.time() - t0) * 1000),
        "vhctyCd": req.vhctyCd,
        "vehicle": {"id": vclass["id"], "label": vclass["label"], "truck": vehicle.truck_note(vclass)},
        "start": req.start.model_dump(),
        "end": req.end.model_dump(),
        "routes": out_routes,
        "sources": {
            "routes": "데모(가상 경로)" if config.DEMO else ("TMAP 화물차 경로안내" if vclass.get("truck") else "TMAP 자동차 경로안내"),
            "risk": "데모(가상 위험지수)" if config.DEMO else "한국도로교통공단 세부링크 도로위험지수",
            "accidents": f"{'데모(가상 사고) · ' if config.DEMO else ''}{acc_path.name}",
        },
        # 사고 이력의 대상 기간(조회 시각과 다름). 자료를 바꾸면 CSV에서 다시 계산된다.
        "cameraRefDate": cams.ref_date if cams else None,
        "accidentPeriod": ({"from": acc.period[0], "to": acc.period[1]} if acc and acc.period else None),
    }
    # 위험지수 조회에 쓸 원본 경로선(솎기 전)을 함께 보관한다
    _cache[key] = (time.time(), result, [r["coords"] for r in routes], [r.get("roadSpans", []) for r in routes])
    return result


_risk_tasks: dict[tuple, asyncio.Task] = {}


@app.post("/api/risk")
async def risk(req: CompareReq):
    """/api/compare로 받은 후보 경로들의 위험지수. 같은 요청이 겹치면 한 번만 조회한다."""
    key = _key(req)
    hit = _cache.get(key)
    if not hit or time.time() - hit[0] >= CACHE_TTL:
        raise HTTPException(409, "비교 결과가 만료되었습니다. 경로 비교를 다시 실행해 주세요.")
    result, raw = hit[1], hit[2]
    spans = hit[3] if len(hit) > 3 else [[] for _ in raw]
    if any(r["risk"].get("pending") for r in result["routes"]):
        task = _risk_tasks.get(key)
        if task is None:
            task = _risk_tasks[key] = asyncio.create_task(_fill_risk(result, raw, req.vhctyCd, spans))
            task.add_done_callback(lambda _: _risk_tasks.pop(key, None))
        await asyncio.shield(task)
        # 공단 서버가 잠깐 끊겨 실패했으면 저장해 두지 않는다 (5분 동안 같은 실패를 보여주지 않고, 다시 비교하면 새로 묻게)
        if any("조회 실패" in (r["risk"].get("reason") or "") for r in result["routes"]):
            _cache.pop(key, None)
    return {
        "riskElapsedMs": result.get("riskElapsedMs"),
        "sources": result["sources"],  # 고속도로구간별 지수를 썼으면 위험지수 출처가 바뀐다
        "routes": [{"id": r["id"], "risk": r["risk"], "reason": r["reason"]} for r in result["routes"]],
    }


async def _fill_risk(result: dict, raw: list, vhcty: str, spans: list | None = None) -> None:
    t0 = time.time()
    try:
        per_route = await koroad.routes_risk(client(), raw, vhcty)
        risks = []
        for i, segs in enumerate(per_route):
            # 고속도로 부분은 TAAS 고속도로구간별 위험지수(약 200m 링크)로 촘촘하게 바꾼다. 실패하면 세부링크 값을 그대로 쓴다.
            hw = None
            if spans and spans[i]:
                try:
                    segs, hw = await hwrisk.refine(client(), raw[i], spans[i], segs, vhcty)
                except (httpx.HTTPError, RuntimeError, ValueError) as e:
                    hw = {"applied": False, "error": str(e) or type(e).__name__}
            risks.append(_risk_summary(segs, hw))
        if any((rk.get("highway") or {}).get("applied") for rk in risks):
            result["sources"]["risk"] = "한국도로교통공단 세부링크 도로위험지수 + 고속도로구간별 도로위험지수(TAAS)"
    except (koroad.KoroadError, httpx.HTTPError, ValueError) as e:
        risks = [{"available": False, "reason": f"위험지수 조회 실패: {str(e) or type(e).__name__}"}] * len(raw)
    for r, rk in zip(result["routes"], risks):
        r["risk"] = rk
        r["reason"] = _reason(rk, r["accidents"])
    result["riskElapsedMs"] = int((time.time() - t0) * 1000)


def _reason(risk: dict, acc: dict) -> str:
    parts = []
    if risk.get("available"):
        if risk["highKm"] > 0:
            parts.append(f"심각·위험 구간 {risk['highKm']:.1f}km")
        else:
            parts.append("심각·위험 구간 없음")
    if acc.get("available"):
        if acc["total"]:
            latest = acc["items"][0]
            parts.append(f"사고 {acc['total']}건 (최근 {latest['date']} {latest['cause'] or ''})".replace(" )", ")"))
        else:
            parts.append("경로상 기록된 사고 없음")
    return " · ".join(parts) or "근거 자료를 불러오지 못했습니다."


_rests: dict[tuple, list] = {}


@app.post("/api/rests")
async def rest_areas(req: RestReq):
    """선택 경로 위(진행 방향) 고속도로 휴게소. 비교 결과 캐시에 있는 원본 경로선을 쓴다."""
    if config.DEMO:
        return {"available": False, "reason": "데모 모드에서는 휴게소를 조회하지 않습니다(졸음쉼터만 표시)."}
    if not config.TMAP_APP_KEY:
        return {"available": False, "reason": "TMAP 키가 없어 휴게소를 조회하지 않았습니다."}
    key = _key(req)
    hit = _cache.get(key)
    if not hit or time.time() - hit[0] >= CACHE_TTL:
        raise HTTPException(409, "비교 결과가 만료되었습니다. 경로 비교를 다시 실행해 주세요.")
    idx = next((i for i, r in enumerate(hit[1]["routes"]) if r["id"] == req.routeId), None)
    if idx is None:
        raise HTTPException(404, "경로를 찾지 못했습니다.")
    rkey = (*key, req.routeId)
    if rkey not in _rests:
        try:
            _rests[rkey] = await rests.along_route(client(), hit[2][idx])
        except (tmap.TmapError, httpx.HTTPError) as e:
            return {"available": False, "reason": f"휴게소 검색 실패: {e}"}
        if len(_rests) > 200:
            _rests.pop(next(iter(_rests)))
    return {"available": True, "items": _rests[rkey], "source": "TMAP 장소검색(고속도로휴게소)"}


_taas: dict[tuple, dict] = {}


@app.post("/api/taas")
async def taas_spots(req: RestReq):
    """선택 경로 150m 안의 TAAS 사고다발지역·위험지역 (주로 출발·도착 근처 시내 도로)."""
    if config.DEMO:
        return {"available": False, "reason": "데모 모드에서는 TAAS 사고다발지역을 조회하지 않습니다."}
    key = _key(req)
    hit = _cache.get(key)
    if not hit or time.time() - hit[0] >= CACHE_TTL:
        raise HTTPException(409, "비교 결과가 만료되었습니다. 경로 비교를 다시 실행해 주세요.")
    idx = next((i for i, r in enumerate(hit[1]["routes"]) if r["id"] == req.routeId), None)
    if idx is None:
        raise HTTPException(404, "경로를 찾지 못했습니다.")
    tkey = (*key, req.routeId)
    if tkey not in _taas:
        truck = bool(vehicle.get(req.vhctyCd, req.vclass).get("truck"))
        try:
            _taas[tkey] = await taas.route_spots(client(), hit[2][idx], truck)
        except (taas.TaasError, httpx.HTTPError) as e:
            return {"available": False, "reason": f"TAAS 조회 실패: {e}"}
        if len(_taas) > 200:
            _taas.pop(next(iter(_taas)))
    return _taas[tkey]


_stations: list[dict] | None = None


@app.get("/api/weather")
async def weather(lat: float, lon: float, date: str, time_: str = Query(alias="time")):
    """사고 시각 인근 ASOS 관측값. 현장 기상이 아니라 가장 가까운 관측소 값이다."""
    global _stations
    if _stations is None:
        _stations = asos.load_stations()
    near = asos.nearest_stations(_stations, lat, lon)
    st = near[0]
    try:
        hour = int(time_.split(":")[0])
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "date는 YYYY-MM-DD, time은 HH:MM 형식이어야 합니다.")
    base = {"station": st, "requested": f"{date} {hour:02d}:00"}
    if config.DEMO:
        return {**base, "available": True, "source": "데모(가상 관측값)", **demo.weather(f"{lat:.4f},{lon:.4f}", date, hour)}
    if not config.DATA_GO_KR_KEY:
        return {**base, "available": False, "reason": "공공데이터포털 키가 없어 ASOS를 조회하지 않았습니다."}
    skipped = []
    for cand in near:
        try:
            obs = await asos.hourly(client(), cand["stnId"], date, hour)
        except asos.NoData:
            skipped.append(cand["name"])  # 그 시각에 아직 없던 관측소(예: 북부산) 등은 다음 관측소로
            continue
        except (asos.AsosError, httpx.HTTPError, ValueError) as e:
            return {**base, "available": False, "reason": str(e)}
        return {**base, "station": cand, "skipped": skipped, "available": True, "source": "기상청 ASOS 시간자료", **obs}
    return {**base, "skipped": skipped, "available": False, "reason": f"가까운 관측소 {len(near)}곳 모두 해당 시각 관측값이 없습니다."}
