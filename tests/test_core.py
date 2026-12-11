import pytest
from fastapi.testclient import TestClient

from app import accidents, config, geo, koroad
from app.main import app


def test_linestring_chunks_respect_limit_and_share_endpoints():
    coords = [(127.0 + i * 0.001, 37.5 + i * 0.0005) for i in range(600)]
    parts = geo.to_linestrings(coords, max_chars=3900)
    assert len(parts) > 1
    assert all(len(p) <= 3900 for p in parts)
    # 조각 사이에 끝점을 공유해 구간이 끊기지 않는다
    assert geo.parse_linestring(parts[0])[-1] == geo.parse_linestring(parts[1])[0]


def test_parse_linestring_formats():
    a = geo.parse_linestring("(126.98 37.57,126.99 37.58)")
    b = geo.parse_linestring("LINESTRING(126.98 37.57, 126.99 37.58)")
    assert a == b == [(126.98, 37.57), (126.99, 37.58)]


def test_koroad_parse_unknown_envelope():
    data = {"response": {"body": {"items": {"item": [{"index": 1, "line_string": "(1 2,3 4)", "anals_value": "3", "anals_grd": "2"}]}}}}
    assert koroad._find_items(data)[0]["anals_grd"] == "2"


def test_route_risk_splits_around_rejected_segment(monkeypatch):
    """구간 하나가 거부되면 반씩 나눠 다시 묻고, 그 구간만 빠진 채 원래 경로 모양으로 돌려준다."""
    import asyncio

    import httpx

    coords = [(127.0 + i * 0.001, 37.0) for i in range(101)]  # 약 9km 직선, 89m 간격
    idx = koroad._sample(coords, 300)
    bad_pt = coords[idx[5]]
    bad = f"{bad_pt[0]:.5f} {bad_pt[1]:.5f}"  # 이 점에서 시작하는 구간은 서버가 거부한다고 가정

    def handler(request: httpx.Request) -> httpx.Response:
        pts = request.url.params["searchLineString"][len("LineString(") : -1].split(",")
        if any(a == bad for a in pts[:-1]):
            return httpx.Response(200, json={"resultCode": "10", "resultMsg": "INVALID_REQUEST_PARAMETER_ERROR"})
        items = [{"index": i + 1, "line_string": f"({pts[i]}, {pts[i + 1]})", "anals_value": "50", "anals_grd": "04"}
                 for i in range(len(pts) - 1)]
        return httpx.Response(200, json={"resultCode": "00", "items": {"item": items}, "totalCount": len(items)})

    monkeypatch.setattr(koroad, "MIN_STEP_M", 300)
    monkeypatch.setattr(koroad, "CHUNK_SEGS", 4)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await koroad.route_risk(c, coords, "01")

    segs = asyncio.run(run())
    starts = [s["coords"][0] for s in segs]
    assert bad_pt not in starts  # 거부된 구간만 빠짐
    assert len(segs) == len(idx) - 2  # 전체 구간 중 1개 제외
    assert segs[0]["coords"] == coords[: idx[1] + 1]  # 원래 꼭짓점을 따라감
    assert all(s["grade"] == 4 for s in segs)


def test_routes_risk_reuses_overlap_between_candidates():
    """두 번째 후보가 첫 후보와 같은 길을 달리면 그 구간은 다시 묻지 않고 같은 값을 쓴다."""
    import asyncio

    import httpx

    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        pts = request.url.params["searchLineString"][len("LineString(") : -1].split(",")
        asked.extend(pts[:-1])
        items = [{"index": i + 1, "anals_value": str(10 + i), "anals_grd": "02"} for i in range(len(pts) - 1)]
        return httpx.Response(200, json={"resultCode": "00", "items": {"item": items}, "totalCount": len(items)})

    a = [(127.0 + i * 0.001, 37.0) for i in range(101)]  # 약 9km 직선
    b = a[:60] + [(127.059 + i * 0.001, 37.0 + i * 0.002) for i in range(1, 30)]  # 앞 5km는 같고 이후 갈라짐

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await koroad.routes_risk(c, [a, b], "01")

    ra, rb = asyncio.run(run())
    asked_a = len(koroad._sample(a, max(koroad.MIN_STEP_M, geo.length(a) / koroad.TARGET_SEGS))) - 1
    assert asked_a < len(asked) < asked_a + len(rb)  # b는 갈라진 뒤만 물었다
    assert rb[0]["coords"][0] == b[0] and rb[0]["grade"] == 2  # 겹친 첫 구간도 값이 채워졌다


def test_real_milepost_format_with_swapped_xy(tmp_path):
    # 도로공사 포털 샘플 행 형식: X좌표값=위도, Y좌표값=경도, 0.1km 간격, 경부선은 부산이 0km
    lat0, lon0, dlat, dlon = 35.24657831, 129.0932068, 0.00067040, 0.00073440
    lines = ["노선번호,도로명,이정,X좌표값,Y좌표값,GRS80X좌표값,GRS80Y좌표값"]
    for k in range(31):
        lines.append(f"10,경부선,{k / 10:.1f},{lat0 + k * dlat:.8f},{lon0 + k * dlon:.7f},390524.29,296459.94")
    mp_path = tmp_path / "mileposts.csv"
    mp_path.write_text("\n".join(lines), encoding="cp949")
    acc_path = tmp_path / "accidents.csv"
    acc_path.write_text(
        "사고년도,사고일자,사고시각,노선명,사고발생이정,방향,사망,부상,원인\n"
        "2024년,2024-05-01,08:10,경부선,1.2,서울,0,1,졸음\n"
        "2025년,2025-02-03,23:40,경부선,2.5,부산,0,0,주시태만\n"
        "2025년,2025-03-03,10:00,경부선,9.9,부산,0,0,기타\n"  # 경로 밖 이정
        "2025년,2025-03-04,10:00,중부선,1.5,하남,0,0,기타\n",  # 다른 노선
        encoding="cp949",
    )
    mp = accidents.load_mileposts(mp_path)
    first = mp.by_road["경부"][0].points[0]
    assert first[1] == pytest.approx(129.0932068) and first[2] == pytest.approx(35.24657831)

    # 이정이 커지는 방향(부산→서울)으로 달리는 경로선
    route = [(lon0 - 0.002, lat0 - 0.002)] + [(lon0 + k * dlon, lat0 + k * dlat) for k in range(0, 31, 5)]
    res = accidents.match(geo.PolylineIndex(route), accidents.load_accidents(acc_path), mp)
    assert [a["km"] for a in res["items"]] == [2.5, 1.2]
    assert res["spans"][0]["travel"] == "이정 증가 방향"


def test_split_sections_filtered_by_direction():
    # 남해선은 영암순천·순천부산 두 구간이 모두 0km부터 시작한다
    a = accidents.Section("남해선(영암순천)", accidents._places("남해선(영암순천)"), [])
    b = accidents.Section("남해선(순천부산)", accidents._places("남해선(순천부산)"), [])
    assert b.places == {"순천", "부산"}
    assert accidents._direction_ok("부산", b, [a, b])
    assert not accidents._direction_ok("영암", b, [a, b])
    assert accidents._direction_ok("순천", b, [a, b])
    assert accidents.milepost_road("서산영덕선(당진대전선)") == accidents.norm_road("당진대전선")
    assert accidents.milepost_road("수도권제1순환선(판교일산)") == accidents.norm_road("수도권제1순환선")


def _line_section():
    # 위도 36도를 따라 동쪽으로 0~90km (0.01도 ≈ 0.9km, 이정 간격 2km 안)
    pts = [(round(i * 0.9, 1), 127.0 + i * 0.01, 36.0) for i in range(101)]
    return accidents.Section("가상선", set(), pts)


def test_direction_place_to_milepost_direction():
    sec = _line_section()
    west, east, mid = (126.8, 36.0), (128.2, 36.0), (127.5, 36.02)
    assert accidents.toward_increasing(sec, east, 10) is True  # 종점 쪽 행선지
    assert accidents.toward_increasing(sec, west, 80) is False  # 시점 쪽 행선지
    assert accidents.toward_increasing(sec, mid, 10) is True  # 구간 중간 지명은 사고 위치에 따라 갈린다
    assert accidents.toward_increasing(sec, mid, 80) is False
    assert accidents.toward_increasing(sec, None, 10) is None
    # 순환선: 더 가까운 쪽으로 돈다
    ring = accidents.Section("순환", set(), [(0, 127.0, 36.0), (10, 127.1, 36.0), (20, 127.1, 36.1), (30, 127.0, 36.1), (40, 127.0, 36.001)])
    assert accidents.toward_increasing(ring, (127.1, 36.1), 5) is True  # 20km 지점까지 +15
    assert accidents.toward_increasing(ring, (127.1, 36.0), 35) is True  # 10km 지점까지 +15 (한 바퀴 넘김)


def test_match_keeps_only_travel_direction():
    sec = _line_section()
    mp = accidents.Mileposts({"가상": [sec]}, "mp")
    rows = [
        {"id": 0, "road": "가상선", "roadKey": "가상", "km": 30.0, "direction": "동쪽", "date": "2025-01-01", "time": "", "dead": 0, "injured": 1, "cause": ""},
        {"id": 1, "road": "가상선", "roadKey": "가상", "km": 31.0, "direction": "서쪽", "date": "2025-01-02", "time": "", "dead": 0, "injured": 1, "cause": ""},
        {"id": 2, "road": "가상선", "roadKey": "가상", "km": 32.0, "direction": "모름", "date": "2025-01-03", "time": "", "dead": 0, "injured": 1, "cause": ""},
    ]
    acc = accidents.Accidents(rows, {"가상": rows}, "acc", False)
    places = {"동쪽": (128.2, 36.0), "서쪽": (126.8, 36.0)}
    line = [(126.95 + i * 0.01, 36.0) for i in range(111)]
    eastbound = geo.PolylineIndex(line)
    out = accidents.match(eastbound, acc, mp, ["가상선"], places)
    assert [a["id"] for a in out["items"]] == [2, 0]
    assert out["direction"] == {"applied": True, "opposite": 1, "unknown": 1}
    westbound = geo.PolylineIndex(line[::-1])
    assert {a["id"] for a in accidents.match(westbound, acc, mp, ["가상선"], places)["items"]} == {1, 2}
    # 지명 표가 없으면 예전처럼 양방향 모두
    assert accidents.match(eastbound, acc, mp, ["가상선"])["total"] == 3


@pytest.mark.skipif(not (config.ACCIDENT_CSV.exists() and config.MILEPOST_CSV.exists()), reason="실제 CSV 없음")
def test_real_directions_split_into_opposite_lanes():
    acc = accidents.load_accidents(config.ACCIDENT_CSV)
    mp = accidents.load_mileposts(config.MILEPOST_CSV)
    places = accidents.load_places(config.DIRECTION_PLACES_CSV)
    assert {a["direction"] for a in acc.rows} <= set(places)
    for road, rows in acc.by_road.items():
        sec = max(mp.by_road[road], key=lambda s: s.points[-1][0] - s.points[0][0])
        first, last = sec.points[0], sec.points[-1]
        if geo.haversine(first[1], first[2], last[1], last[2]) < accidents.RING_M:
            continue  # 순환선은 위치마다 방향이 달라 이 검사에서 뺀다
        counts: dict[str, list[int]] = {}
        for a in rows:
            t = accidents.toward_increasing(sec, places[a["direction"]], a["km"])
            if t is not None:
                counts.setdefault(a["direction"], [0, 0])[t] += 1
        top = sorted(counts, key=lambda d: -sum(counts[d]))[:2]
        if len(top) < 2:
            continue
        signs = {d: counts[d][1] > counts[d][0] for d in top}
        assert signs[top[0]] != signs[top[1]], (road, counts)


@pytest.mark.skipif(not (config.ACCIDENT_CSV.exists() and config.MILEPOST_CSV.exists()), reason="실제 CSV 없음")
def test_real_csv_roads_all_have_mileposts():
    acc = accidents.load_accidents(config.ACCIDENT_CSV)
    mp = accidents.load_mileposts(config.MILEPOST_CSV)
    assert sorted(set(acc.by_road) - set(mp.by_road)) == []


@pytest.mark.skipif(not config.ACCIDENT_CSV.exists(), reason="data/accidents.csv 없음")
def test_real_accident_csv_loads():
    acc = accidents.load_accidents(config.ACCIDENT_CSV)
    assert len(acc.rows) > 4000
    assert "경부" in acc.by_road and "광주대구" in acc.by_road and "서울양양" in acc.by_road
    assert all(len(r["date"]) == 10 for r in acc.rows)


def test_road_name_and_date_normalization():
    assert accidents.norm_road("경부고속도로") == accidents.norm_road("경부선") == "경부"
    assert accidents.norm_road("ㄱ광주대구선") == "광주대구"
    assert accidents.norm_road("서1울양양선") == "서울양양"
    assert accidents.norm_road("수도권제1순환선") == "서울외곽순환"
    assert accidents.norm_road("남해제1지선") == "남해제1지"
    assert accidents._norm_date("2024", "20240302") == "2024-03-02"
    assert accidents._norm_date("2024", "03-02") == "2024-03-02"
    assert accidents._norm_time("930") == "09:30"
    assert accidents._norm_time("13:05") == "13:05"


def test_turn_text_like_tmap_banner():
    from app.tmap import _turn_text

    assert _turn_text({"turnType": 13, "description": "염천교 앞에서 서울역 방면으로 우회전 후 통일로를 따라 337m 이동"}) == "염천교 앞"
    assert _turn_text({"turnType": 117, "description": "문화역서울284 방면으로 오른쪽 방향 후 칠패로를 따라 86m 이동"}) == "문화역서울284 방면"
    assert _turn_text({"turnType": 13, "description": "교차로에서 우회전 후 청파로를 따라 603m 이동"}) == "청파로"
    assert _turn_text({"turnType": 201, "description": "도착"}) == "목적지"


def test_pwa_files_served():
    with TestClient(app) as c:
        sw = c.get("/sw.js")
        assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
        manifest = c.get("/static/manifest.webmanifest").json()
        assert manifest["display"] == "standalone"
        for icon in manifest["icons"]:
            assert c.get(icon["src"]).status_code == 200
        # 서비스 워커가 미리 받아 두는 화면 파일이 실제로 있는지 (버전 쿼리 포함)
        import re

        for path in re.findall(r'"(/static/[^"]+)"', sw.text):
            assert c.get(path).status_code == 200, path


def test_devcert_includes_lan_ip(tmp_path, monkeypatch):
    import ipaddress

    from cryptography import x509

    from app import devcert

    monkeypatch.setattr(devcert, "CERT_DIR", tmp_path)
    _, cert_path = devcert.make("192.168.0.77")
    cert = x509.load_pem_x509_certificate(open(cert_path, "rb").read())
    ips = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)
    assert ipaddress.ip_address("192.168.0.77") in ips


@pytest.mark.skipif(not config.DEMO, reason="키가 설정된 실데이터 모드")
def test_demo_compare_end_to_end():
    c = TestClient(app)
    r = c.post("/api/compare", json={"start": {"lat": 37.5547, "lon": 126.9707}, "end": {"lat": 37.2659, "lon": 127.0016}})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "demo"
    assert len(body["routes"]) == 3
    gyeongbu = next(x for x in body["routes"] if "추천" in x["labels"])
    assert gyeongbu["accidents"]["total"] > 0
    assert gyeongbu["risk"]["available"]


def test_official_asos_station_list():
    from app import asos

    st = asos.load_stations()
    assert len(st) >= 90  # 기상청 지점정보 기준 ASOS 96~97곳
    ids = {s["stnId"] for s in st}
    assert {"108", "174", "137", "296"} <= ids  # 서울, 순천, 상주, 북부산
    near = asos.nearest_stations(st, 34.95, 127.49, 3)  # 순천 부근
    assert near[0]["name"] == "순천" and near[0]["distanceKm"] < near[1]["distanceKm"]


def test_weather_falls_back_when_nearest_station_has_no_data(monkeypatch):
    from app import asos, main

    calls = []

    async def fake_hourly(client, stn_id, date, hour):
        calls.append(stn_id)
        if len(calls) == 1:
            raise asos.NoData("해당 시각 관측값이 없습니다.")
        return {"tm": f"{date} {hour:02d}:00", "values": {"기온(°C)": "1.0"}}

    monkeypatch.setattr(config, "DEMO", False)
    monkeypatch.setattr(config, "DATA_GO_KR_KEY", "x")
    monkeypatch.setattr(asos, "hourly", fake_hourly)
    with TestClient(app) as c:
        w = c.get("/api/weather", params={"lat": 35.2178, "lon": 128.9602, "date": "2023-03-15", "time": "10:00"}).json()
    assert w["available"] and len(calls) == 2
    assert w["skipped"] == ["북부산"] and w["station"]["stnId"] == calls[1]


def test_same_route_merges_only_near_identical_candidates():
    from app import tmap

    line = [(127.0 + i * 0.001, 37.0) for i in range(200)]
    a = {"distanceM": 17800, "coords": line}
    assert tmap._same_route(a, {"distanceM": 17830, "coords": [(x + 0.0005, y) for x, y in line]})  # 같은 길
    assert not tmap._same_route(a, {"distanceM": 17900, "coords": line})  # 거리 100m 차이
    detour = line[:100] + [(x, y + 0.01) for x, y in line[100:]]
    assert not tmap._same_route(a, {"distanceM": 17800, "coords": detour})  # 중간부터 다른 길


def test_vehicle_class_sets_toll_type_and_truck_route():
    import asyncio

    from app import tmap, vehicle

    sent = []

    class FakeClient:
        async def post(self, url, params=None, json=None, headers=None):
            sent.append((url, json))
            feats = [
                {"geometry": {"type": "Point", "coordinates": [127.0, 37.0]}, "properties": {"totalTime": 600, "totalDistance": 10000, "totalFare": 1000}},
                {"geometry": {"type": "LineString", "coordinates": [[127.0, 37.0], [127.1, 37.0]]}, "properties": {"time": 600, "distance": 10000}},
            ]
            import httpx

            return httpx.Response(200, json={"features": feats})

    s, e = {"lat": 37.0, "lon": 127.0}, {"lat": 37.0, "lon": 127.1}
    asyncio.run(tmap.candidate_routes(FakeClient(), s, e, vehicle.get("02", "bus-m")))
    assert len(sent) == 3 and all(u.endswith("/routes") and "/truck/" not in u and b["carType"] == "2" for u, b in sent)

    sent.clear()
    routes = asyncio.run(tmap.candidate_routes(FakeClient(), s, e, vehicle.get("04", "t4")))
    (url, body), = sent  # 화물차 경로는 탐색 옵션과 관계없이 1개라 한 번만 묻는다
    assert url.endswith("/truck/routes") and body["carType"] == "4"
    assert body["truckHeight"] == "370" and body["truckTotalWeight"] == "26000"
    assert routes[0]["labels"] == ["화물차 경로"]

    assert vehicle.get("04", "bus-m")["id"] == "t1"  # 다른 차종의 구분은 기본값으로

    sent.clear()
    routes = asyncio.run(tmap.candidate_routes(FakeClient(), s, e, vehicle.get("01", "car"), single=True))
    (url, body), = sent  # 주행 중 경로 이탈: TMAP 추천 1개만
    assert body["searchOption"] == "0" and routes[0]["labels"] == ["추천"]


def test_rest_areas_keep_only_travel_side(monkeypatch):
    """동쪽으로 가는 경로: 우측통행이라 남쪽(오른쪽) 휴게소만 남고, 먼 곳·반대편은 빠진다."""
    import asyncio

    from app import rests, tmap

    pois = [
        {"name": "가휴게소 부산방향[경부선]", "lat": 36.998, "lon": 127.05},  # 오른쪽(남), 약 220m
        {"name": "가휴게소 서울방향[경부선]", "lat": 37.002, "lon": 127.05},  # 왼쪽(북) → 반대 방향
        {"name": "나휴게소[경부선]", "lat": 37.002, "lon": 127.08},  # 방향 없는 통합 휴게소 → 남김
        {"name": "다휴게소 부산방향", "lat": 36.95, "lon": 127.09},  # 경로에서 5km 남짓 → 뺌
    ]

    async def fake(client, lon, lat, radius_km=33):
        return pois

    monkeypatch.setattr(tmap, "search_rest_areas", fake)
    coords = [(127.0 + i * 0.001, 37.0) for i in range(101)]
    out = asyncio.run(rests.along_route(None, coords))
    assert [x["name"] for x in out] == ["가휴게소 (부산방향)", "나휴게소"]
    assert out[0]["along"] < out[1]["along"]


def test_tmap_error_message_is_decoded():
    import httpx

    from app import tmap

    r = httpx.Response(400, content='{"error":{"code":"4001","message":"화물차 높이제한으로 목적지에 도착할 수 없습니다."}}'.encode())
    assert tmap._error_text(r) == "화물차 높이제한으로 목적지에 도착할 수 없습니다."


@pytest.mark.skipif(not config.DEMO, reason="키가 설정된 실데이터 모드")
def test_demo_compare_reports_vehicle_class():
    c = TestClient(app)
    body = c.post("/api/compare", json={"start": {"lat": 37.5547, "lon": 126.9707}, "end": {"lat": 37.2659, "lon": 127.0016}, "vhctyCd": "04", "vclass": "t3"}).json()
    assert body["vehicle"]["id"] == "t3" and "높이 3.4m" in body["vehicle"]["truck"]


def test_uncovered_finds_highway_without_accident_data():
    """사고 이정 자료가 덮지 않는 고속도로 구간(예: 민자고속도로)만 빈 구간으로 낸다."""
    road_spans = [["중부내륙 고속도로", 0, 100_000], ["상주영천 고속도로", 100_000, 190_000], ["경부 고속도로", 190_000, 200_000]]
    covered = [[200, 99_800], [190_100, 199_900]]  # 이정 점이 구간 끝에서 조금씩 안쪽
    gaps = accidents.uncovered(road_spans, covered)
    assert [(g["name"], g["km"]) for g in gaps] == [("상주영천 고속도로", 89.7)]  # 이정 끝 300m 여유를 둔다
    assert accidents.uncovered(road_spans, None) == []  # 이정 자료가 없으면 판단하지 않는다
    assert accidents.uncovered([["짧은 고속도로", 0, 1500]], []) == []  # 2km 미만은 알리지 않는다


def test_nonsan_cheonan_is_not_merged_into_honam():
    """논산천안선은 이정을 따로 매겨(논산 0km) 호남선 사고 이정과 맞지 않는다. 호남 사고가 천안~논산에 붙으면 안 된다."""
    assert accidents.milepost_road("논산천안선") == "논산천안"
    assert accidents.milepost_road("논산천안선/호남선") == "호남"


def test_taas_utmk_conversion_and_parsing():
    """TAAS 링크기반 위험지역은 UTM-K 좌표로 온다. 서울시청 부근으로 바뀌는지와 원인 목록 정리를 본다."""
    from app import taas

    lon, lat = taas.utmk_to_wgs84(953898, 1952032)
    assert abs(lon - 126.978) < 0.002 and abs(lat - 37.5665) < 0.002
    s = taas._parse("위험지역", {"cntpnt_utmk_x_crd": "953898", "cntpnt_utmk_y_crd": "1952032", "tot_acc_cnt": "12",
                                 "tot_dth_dnv_cnt": "1", "tot_se_dnv_cnt": "2", "tot_sl_dnv_cnt": "3", "tot_wnd_dnv_cnt": "0",
                                 "cause_anals_ty_nm": "['U턴중', '기타', '안전거리미확보']", "acc_risk_area_nm": "서울특별시 중구내에서 2025년도에 …"})
    assert s["count"] == 12 and s["dead"] == 1 and s["injured"] == 5
    assert s["causes"] == ["U턴중", "안전거리미확보"]  # '기타'는 원인 안내에서 뺀다
    assert taas._short("경기 성남시 중원구 성남동(모란삼거리 부근)") == "모란삼거리 부근"
    assert taas._rule_place("경기도 성남시 중원구내에서 2025년도에 반경50m") == "성남시 중원구 위험지역"


def test_taas_key_is_decoded():
    """TAAS 마이페이지에서 복사한 키는 %2B·%2F로 인코딩되어 있어 그대로 보내면 '등록되지 않은 서비스키'가 된다."""
    import importlib, os
    from app import config

    old = os.environ.get("TAAS_AUTH_KEY")
    os.environ["TAAS_AUTH_KEY"] = "ab%2Bcd%2Fef"
    try:
        assert importlib.reload(config).TAAS_AUTH_KEY == "ab+cd/ef"
    finally:
        if old is None:
            os.environ.pop("TAAS_AUTH_KEY")
        else:
            os.environ["TAAS_AUTH_KEY"] = old
        importlib.reload(config)


def test_highway_section_links_follow_route_direction():
    """고속도로구간별 링크는 경로 30m 안·같은 방향만 쓰고, 노선 이름은 TAAS 이름으로 맞춘다."""
    from app import geo, hwrisk

    assert hwrisk.taas_roads("상주영천 고속도로") == ["상주영천고속도로"]
    assert hwrisk.taas_roads("서산영덕 고속도로") == ["당진영덕고속도로"]
    assert hwrisk.taas_roads("관문대로") == []
    route = [(127.0 + i * 0.001, 37.0) for i in range(101)]  # 동쪽으로 약 8.9km
    idx = geo.PolylineIndex(route)
    same = {"pts": [(127.010, 37.0001), (127.012, 37.0001)], "value": 5, "grade": 2}
    opposite = {"pts": [(127.012, 37.0002), (127.010, 37.0002)], "value": 9, "grade": 4}
    far = {"pts": [(127.010, 37.01), (127.012, 37.01)], "value": 9, "grade": 4}
    assert hwrisk._on_route(idx, same, 0, 1e9) is not None
    assert hwrisk._on_route(idx, opposite, 0, 1e9) is None
    assert hwrisk._on_route(idx, far, 0, 1e9) is None
    assert hwrisk._subtract((0, 100), [(20, 30), (60, 200)]) == [(0, 20), (30, 60)]
    assert hwrisk._union_len([(0, 10), (5, 20), (30, 40)]) == 30


def test_highway_links_fall_back_to_saved_values_when_quota_hit(monkeypatch):
    """TAAS 하루 한도로 호출이 막히면, 저장해 둔 같은 차종 값을 기간과 관계없이 쓰고 그 사실을 알린다.
    링크 모양은 차종끼리 공유해서, 다른 차종으로 받은 모양만 있어도 경로에 걸린 구간만 묻는다."""
    import asyncio, time
    from app import geo, hwrisk

    route = [(127.0 + i * 0.001, 37.0) for i in range(101)]
    idx = geo.PolylineIndex(route)
    link = {"pts": [(127.010, 37.0001), (127.012, 37.0001)], "value": 3.0, "grade": 2}
    far = {"pts": [(128.0, 36.0), (128.002, 36.0)], "value": 1.0, "grade": 1}
    monkeypatch.setattr(hwrisk, "SECTIONS", {"시험고속도로": ["가IC-나IC", "다IC-라IC"]})
    old = time.time() - 6 * 3600  # 6시간 전 값
    monkeypatch.setattr(hwrisk, "_cache", {("시험고속도로", "가IC-나IC", "01"): (old, [link]),
                                           ("시험고속도로", "다IC-라IC", "03"): (old, [far])})
    asked = []

    async def blocked(client, road, sct, vhcty, sem, max_age):
        asked.append((sct, vhcty))
        raise hwrisk.QuotaError("막힘")

    monkeypatch.setattr(hwrisk, "_section", blocked)
    links, meta = asyncio.run(hwrisk._road_links(None, "시험고속도로", "01", idx, None))
    assert asked == [("가IC-나IC", "01")]  # 경로에서 먼 '다IC-라IC'는 묻지 않는다 (모양은 택시(03)로 받은 것)
    assert links == [link] and meta["limited"] and 5.5 * 3600 < meta["stale"] < 6.5 * 3600


def test_vworld_tile_proxy_rejects_bad_requests(monkeypatch):
    """브이월드 타일 중계는 정해진 배경지도·확대 단계만 받고, 키가 없으면 타일을 내주지 않는다(키는 브라우저로 나가지 않음)."""
    client = TestClient(app)
    monkeypatch.setattr(config, "VWORLD_KEY", "")
    assert client.get("/tiles/vworld/white/12/1587/3492.png").status_code == 404
    monkeypatch.setattr(config, "VWORLD_KEY", "test-key")
    assert client.get("/tiles/vworld/unknown/12/1587/3492.png").status_code == 404
    assert client.get("/tiles/vworld/white/3/1/1.png").status_code == 404  # 브이월드는 6~19단계
    assert client.get("/tiles/vworld/white/12/1587/abc.png").status_code == 404


def test_tts_checks_input_and_falls_back_without_key(monkeypatch):
    """클라우드 목소리: 정해진 목소리·빠르기·길이만 받고, 키가 없으면 503(화면은 기기 목소리로 읽는다)·빈 목록."""
    from app import tts
    client = TestClient(app)
    monkeypatch.setattr(config, "AZURE_SPEECH_KEY", "")
    monkeypatch.setattr(tts, "_voices", None)
    assert client.get("/api/tts/voices").json() == {"available": False, "voices": []}
    assert client.get("/api/tts", params={"text": "안녕하세요 테스트 문장 없음", "voice": "ko-KR-SunHiNeural"}).status_code == 503
    assert client.get("/api/tts", params={"text": "안녕", "voice": "en-US-JennyNeural"}).status_code == 400
    assert client.get("/api/tts", params={"text": "안녕", "rate": "2"}).status_code == 400
    assert client.get("/api/tts", params={"text": "가" * 301}).status_code == 400
    assert "&lt;b&gt;" in tts.ssml("<b>", "ko-KR-SunHiNeural", "1")  # 문장 속 꺾쇠가 SSML을 깨지 않게


def test_tts_caches_audio_and_pauses_after_quota(monkeypatch, tmp_path):
    """같은 문장은 저장본을 다시 쓰고(Azure 호출 1번), 429(한도)면 한동안 Azure를 부르지 않는다."""
    import asyncio
    import httpx
    from app import tts
    monkeypatch.setattr(config, "AZURE_SPEECH_KEY", "test-key")
    monkeypatch.setattr(tts, "TTS_DIR", tmp_path)
    monkeypatch.setattr(tts, "_blocked_until", 0.0)
    calls = []

    def handler(req):
        calls.append(req.content.decode())
        return httpx.Response(429 if "한도" in calls[-1] else 200, content=b"ID3mp3")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            a = await tts.speak(c, "300미터 앞 우회전입니다", "ko-KR-SunHiNeural", "1")
            b = await tts.speak(c, " 300미터 앞  우회전입니다 ", "ko-KR-SunHiNeural", "1")
            with pytest.raises(tts.TtsError):
                await tts.speak(c, "한도 초과 문장", "ko-KR-SunHiNeural", "1")
            with pytest.raises(tts.TtsError):
                await tts.speak(c, "다른 문장", "ko-KR-SunHiNeural", "1")
            return a, b
    a, b = asyncio.run(run())
    assert a == b == b"ID3mp3"
    assert len(calls) == 2 and "ko-KR-SunHiNeural" in calls[0]  # 저장본 재사용 + 한도 뒤에는 묻지 않음
    assert not tts.available()


def test_public_demo_clears_keys_and_skips_dotenv(tmp_path):
    """Public demo startup ignores .env and inherited provider/test credentials."""
    import os
    import shutil
    import subprocess
    import sys

    from app import config

    temp_app = tmp_path / "app"
    temp_app.mkdir()
    (temp_app / "__init__.py").write_text("", encoding="utf-8")
    shutil.copyfile(config.__file__, temp_app / "config.py")
    (tmp_path / ".env").write_text("PUBLIC_DEMO_TEST_SENTINEL=loaded\n", encoding="utf-8")

    keys = (
        "TMAP_APP_KEY",
        "DATA_GO_KR_KEY",
        "TAAS_AUTH_KEY",
        "VWORLD_KEY",
        "AZURE_SPEECH_KEY",
        "KMA_AUTH_KEY",
        "TEST_USER",
        "TEST_PASS",
    )
    child_env = os.environ.copy()
    child_env["PYTHONPATH"] = str(tmp_path)
    child_env["SAFEROUTE_PUBLIC_DEMO"] = "1"
    for key in keys:
        child_env[key] = "dummy-inherited-value"

    script = (
        "from app import config; import os; "
        f"keys = {keys!r}; "
        "assert config.PUBLIC_DEMO and config.DEMO; "
        "assert not any(os.environ.get(k) for k in keys); "
        "assert not any(getattr(config, k) for k in keys[:6]); "
        "assert os.getenv('PUBLIC_DEMO_TEST_SENTINEL') is None; "
        "print('public-demo-isolated')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"isolated config failed: {result.stderr}"
    assert result.stdout.strip() == "public-demo-isolated"


def test_status_marks_public_demo_for_correct_message(monkeypatch):
    """Status distinguishes the public synthetic instance from an ordinary no-key demo."""
    client = TestClient(app)
    monkeypatch.setattr(config, "PUBLIC_DEMO", True)
    monkeypatch.setattr(config, "DEMO", True)
    public = client.get("/api/status").json()
    assert public["mode"] == "demo"
    assert public.get("publicDemo") is True

    monkeypatch.setattr(config, "PUBLIC_DEMO", False)
    regular = client.get("/api/status").json()
    assert regular["mode"] == "demo"
    assert regular.get("publicDemo") is False


def test_public_demo_allows_external_request_without_auth(monkeypatch):
    """The explicit synthetic demo is reachable through Cloudflare without test credentials."""
    client = TestClient(app)
    monkeypatch.setattr(config, "PUBLIC_DEMO", True, raising=False)
    monkeypatch.setattr(config, "DEMO", True)
    monkeypatch.setattr(config, "TEST_USER", "")
    monkeypatch.setattr(config, "TEST_PASS", "")
    refresh_calls = []
    monkeypatch.setattr(config, "refresh_test_login", lambda: refresh_calls.append("called"))

    response = client.get("/api/status", headers={"cf-connecting-ip": "203.0.113.10"})
    assert response.status_code == 200
    assert refresh_calls == []
    body = response.json()
    assert body["mode"] == "demo"
    assert all(body["sources"][key] is False for key in ("tmap", "koroad", "asos", "taas", "vworld", "tts"))


def test_public_demo_flag_does_not_bypass_live_auth(monkeypatch):
    """The public-demo switch cannot make live mode anonymously reachable."""
    client = TestClient(app)
    monkeypatch.setattr(config, "PUBLIC_DEMO", True, raising=False)
    monkeypatch.setattr(config, "DEMO", False)
    monkeypatch.setattr(config, "TEST_USER", "")
    monkeypatch.setattr(config, "TEST_PASS", "")
    monkeypatch.setattr(config, "refresh_test_login", lambda: None)

    response = client.get("/api/status", headers={"cf-connecting-ip": "203.0.113.11"})
    assert response.status_code == 503


def test_public_demo_compare_uses_synthetic_routes_without_tmap(monkeypatch):
    """An anonymous public comparison succeeds without calling the live TMAP provider."""
    import importlib

    from app import tmap

    main_module = importlib.import_module("app.main")
    monkeypatch.setattr(main_module, "_cache", {})
    monkeypatch.setattr(config, "PUBLIC_DEMO", True, raising=False)
    monkeypatch.setattr(config, "DEMO", True)
    monkeypatch.setattr(config, "TEST_USER", "")
    monkeypatch.setattr(config, "TEST_PASS", "")
    monkeypatch.setattr(config, "refresh_test_login", lambda: None)
    monkeypatch.setattr(tmap, "candidate_routes", lambda *args, **kwargs: pytest.fail("demo called live TMAP"))

    response = TestClient(app).post(
        "/api/compare",
        headers={"cf-connecting-ip": "203.0.113.12"},
        json={"start": {"lat": 37.5547, "lon": 126.9707}, "end": {"lat": 37.2659, "lon": 127.0016}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "demo"
    assert len(body["routes"]) == 3


def test_external_tunnel_requests_need_test_login(monkeypatch):
    """임시 터널(cf- 머리글)로 온 요청만 테스트 아이디·비밀번호를 묻고, 내 PC 접속은 묻지 않는다."""
    import base64
    client = TestClient(app)
    ext = {"cf-connecting-ip": "203.0.113.5"}
    basic = lambda u, p: {"authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}
    monkeypatch.setattr(config, "refresh_test_login", lambda: None)  # 실제 .env 대신 아래 값으로 시험
    monkeypatch.setattr(config, "TEST_USER", "")
    monkeypatch.setattr(config, "TEST_PASS", "")
    assert client.get("/api/status").status_code == 200            # 내 PC
    assert client.get("/api/status", headers=ext).status_code == 503  # 비밀번호 미설정이면 외부 차단
    monkeypatch.setattr(config, "TEST_USER", "tester")
    monkeypatch.setattr(config, "TEST_PASS", "pw-123")
    r = client.get("/api/status", headers=ext)
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    assert client.get("/api/status", headers={**ext, **basic("tester", "wrong")}).status_code == 401
    assert client.get("/api/status", headers={**ext, **basic("tester", "pw-123")}).status_code == 200
    assert client.get("/static/icons/icon-192.png", headers=ext).status_code == 200  # 아이콘은 열어 둔다


def test_test_login_rereads_env_without_restart(monkeypatch, tmp_path):
    """.env의 TEST_PASS를 바꾸면 서버를 다시 켜지 않아도 바로 새 비밀번호를 쓴다."""
    import os
    env = tmp_path / ".env"
    env.write_text("TMAP_APP_KEY=x" + chr(10) + "TEST_USER=tester" + chr(10) + "TEST_PASS=old" + chr(10), encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "_env_seen", [0.0])
    config.refresh_test_login()
    assert (config.TEST_USER, config.TEST_PASS) == ("tester", "old")
    env.write_text("TEST_USER=tester" + chr(10) + "TEST_PASS='new pw'" + chr(10), encoding="utf-8")
    os.utime(env, (1, 2))  # 수정 시각이 바뀐 것으로
    config.refresh_test_login()
    assert config.TEST_PASS == "new pw"


def test_highway_partial_cover_keeps_detail_risk_elsewhere(monkeypatch):
    """고속도로 10km 중 TAAS 링크가 6km만 덮으면, 덮은 6km만 바꾸고 나머지 4km는 세부링크 값을 그대로 둔다."""
    import asyncio
    from app import geo, hwrisk
    route = [(127.0 + i * 0.001, 37.0) for i in range(121)]       # 동쪽으로 약 10.7km
    cum = geo.PolylineIndex(route).cum
    at = lambda m: min(range(len(cum)), key=lambda i: abs(cum[i] - m))
    links = [{"pts": route[at(k * 1000):at(k * 1000 + 1000) + 1], "value": 9.0, "grade": 3} for k in range(6)]  # 0~6km
    monkeypatch.setattr(config, "TAAS_AUTH_KEY", "test")
    monkeypatch.setattr(hwrisk, "SECTIONS", {"시험고속도로": ["가IC-나IC"]})
    monkeypatch.setattr(hwrisk, "taas_roads", lambda name: ["시험고속도로"])
    monkeypatch.setattr(hwrisk, "_save_cache", lambda: None)

    async def fake_links(client, road, vhcty, index, sem):
        return links, {"stale": 0.0, "limited": False}
    monkeypatch.setattr(hwrisk, "_road_links", fake_links)
    old = [{"coords": route, "value": 2.0, "grade": 1}]          # 기존 세부링크 1개(경로 전체)
    span_end = cum[at(10000)]
    segs, info = asyncio.run(hwrisk.refine(None, route, [("시험고속도로", 0.0, span_end)], old, "01"))
    assert info["applied"]
    kept = [s for s in segs if s["value"] == 2.0]
    assert kept, "덮지 못한 4km의 세부링크 값이 사라졌습니다"
    kept_m = sum(geo.length(s["coords"]) for s in kept)
    assert 4000 < kept_m < 5200  # 6km 이후 끝까지(약 4.7km)는 옛 값 유지
    assert any(s["value"] == 9.0 for s in segs)


def test_cameras_on_route_keep_own_direction_and_pair_sections(tmp_path):
    from app import cameras, geo
    # 북쪽으로 10km 곧은 길 (경도 127.0). 오른쪽 = 동쪽(+경도)
    route = [(127.0, 37.0 + k * 0.001) for k in range(91)]
    dx = 1 / (111320 * 0.7986)  # 위도 37도에서 경도 1m
    head = "id,sido,sigungu,road_kind,route_no,route_name,direction,address,lat,lon,place,kind,limit,section_pos,section_len,zone,year,ref_date\n"
    rows = [
        # 내 방향 과속 카메라(오른쪽 8m) — 차로별로 두 대 올라와도 하나로
        f"A1,,,시도,,,1,,37.010,{127.0 + 8 * dx},앞(남→북) 1차로,1,60,,,99,2020,2026-10-01",
        f"A2,,,시도,,,1,,37.0101,{127.0 + 9 * dx},앞(남→북) 2차로,01,60,,,99,2020,2026-10-01",
        # 반대 방향(왼쪽 20m)은 뺀다
        f"B1,,,시도,,,2,,37.020,{127.0 - 20 * dx},건너편(북→남),1,60,,,99,2020,2026-10-01",
        # 불법주정차는 뺀다
        f"C1,,,시도,,,1,,37.030,{127.0 + 5 * dx},주차장 앞,4,0,,,,2020,2026-10-01",
        # 구간단속: 4km 시점 → 7km 종점 (단속구간위치구분)
        f"D1,,,일반국도,,,1,,37.040,{127.0 + 6 * dx},(시점),99,80,1,3,99,2020,2026-10-22",
        f"D2,,,일반국도,,,1,,37.070,{127.0 + 6 * dx},(종점),99,80,2,3,99,2020,2026-10-22",
        # 반대 방향 구간: 종점이 먼저(8km), 시점이 나중(8.5km) → 짝이 아니다
        f"E1,,,고속국도,,OO고속도로,2,,37.080,{127.0 - 25 * dx},고속도로 10km(종점),1,100,,,99,2020,2026-10-01",
        f"E2,,,고속국도,,OO고속도로,2,,37.085,{127.0 - 25 * dx},고속도로 20km(시점),1,100,,,99,2020,2026-10-01",
    ]
    p = tmp_path / "cameras.csv"
    p.write_text(head + "\n".join(rows) + "\n", encoding="utf-8")
    cs = cameras.load_cameras(p)
    assert cs.ref_date == "2026-10-22"
    out = cameras.along_route(cs, geo.PolylineIndex(route))
    assert [(c["kind"], c["limit"]) for c in out["points"]] == [("speed", 60)]
    assert abs(out["points"][0]["at"] - 1110) < 30
    assert len(out["sections"]) == 1
    s = out["sections"][0]
    assert s["limit"] == 80 and abs(s["from"] - 4440) < 30 and abs(s["to"] - 7770) < 30


def test_camera_kind_codes():
    from app.cameras import _kind
    assert _kind("1", "", 60) == "speed"
    assert _kind("02", "", 50) == "both"
    assert _kind("2", "", 0) == "signal"
    assert _kind("01+02", "", 60) == "both"
    assert _kind("4", "", 0) is None and _kind("3", "", 0) is None
    assert _kind("99", "01", 100) == "section_start" and _kind("99", "2", 100) == "section_end"
    assert _kind("1", "", 100, "영동고속도로 151.5km(시점)", True) == "section_start"
    assert _kind("99", "", 0) is None
