"""District resolution, geocoding, subway-station proximity.

Walking-time model (explicit, configurable):
    t_walk[min] = d_straight[m] × k_circuity / v[m/min]
    defaults k = 1.3, v = 75 m/min (4.5 km/h)  →  15 min ⇔ d_straight ≤ 865 m
Station coordinates: Wikidata station centroids (data/stations.csv), ±100–200 m vs. exits.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path

from .http import Http, SourceUnavailable

DATA = Path(__file__).resolve().parent.parent / "data"
CACHE = DATA / "cache" / "geocode.json"

SEOUL_GU = ["종로구", "중구", "용산구", "성동구", "광진구", "동대문구", "중랑구", "성북구", "강북구", "도봉구",
            "노원구", "은평구", "서대문구", "마포구", "양천구", "강서구", "구로구", "금천구", "영등포구", "동작구",
            "관악구", "서초구", "강남구", "송파구", "강동구"]
_GU_RE = re.compile("(" + "|".join(sorted(SEOUL_GU, key=len, reverse=True)) + ")")
_PRECISE_TYPES = {"house", "building", "apartments", "residential", "yes", "commercial", "retail", "office",
                  "construction", "hotel", "dormitory"}


@lru_cache(maxsize=1)
def stations() -> list[dict]:
    with open(DATA / "stations.csv", encoding="utf-8") as f:
        return [dict(r, lat=float(r["lat"]), lon=float(r["lon"])) for r in csv.DictReader(f)
                if r.get("kind", "rail") == "rail"]


@lru_cache(maxsize=1)
def dong_map() -> dict[str, list[str]]:
    return json.loads((DATA / "seoul_dong_gu.json").read_text(encoding="utf-8"))


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_station(lat: float, lon: float) -> tuple[str, float]:
    best = min(stations(), key=lambda s: haversine_m(lat, lon, s["lat"], s["lon"]))
    return best["name"], haversine_m(lat, lon, best["lat"], best["lon"])


def walk_minutes(dist_m: float, circuity: float = 1.3, speed_m_per_min: float = 75.0) -> float:
    return dist_m * circuity / speed_m_per_min


def station_by_name(name: str) -> dict | None:
    name = name.strip()
    if not name.endswith("역"):
        name += "역"
    for s in stations():
        if s["name"] == name:
            return s
    return None


def districts_in_text(text: str) -> list[str]:
    """Seoul 자치구 named in text, else inferred from 동/지구 tokens (may be ambiguous)."""
    found = list(dict.fromkeys(_GU_RE.findall(text or "")))
    if found:
        return found
    cands: list[str] = []
    for tok in re.findall(r"[가-힣]{2,10}", text or ""):
        base = re.sub(r"^서울(특별시)?", "", tok)
        if len(base) < 2:
            continue
        # 1) gu short name at token start: "관악봉천" → 관악구, "강서염창" → 강서구
        hit = next((g for g in _GU_SHORT if base.startswith(g[:-1])), None)
        if hit:
            cands.append(hit)
            continue
        # 2) longest known 동/지구 name contained in the token: "공릉" in "서울공릉"
        best = None
        for L in range(min(len(base), 5), 1, -1):
            for i in range(0, len(base) - L + 1):
                sub = base[i:i + L]
                if sub in dong_map() and sub not in _DONG_STOP:
                    best = sub
                    break
            if best:
                break
        if best:
            cands.extend(dong_map()[best])
    return list(dict.fromkeys(cands))


# 2+ char gu names usable as prefixes (중구 excluded: "중" is too ambiguous)
_GU_SHORT = sorted([g for g in SEOUL_GU if len(g) >= 3], key=len, reverse=True)
# frequent words that collide with neighbourhood names
_DONG_STOP = {"신혼", "신생", "주택", "임대", "공공", "행복", "희망", "국민", "청년", "모집", "공고", "예비", "입주",
              "매입", "전세", "장기", "통합", "정정", "추가", "잔여", "세대", "하반", "상반", "일반", "든든", "도시",
              "마을", "센터", "타운", "단지", "본부", "지역", "서울", "주거", "가구", "원룸", "생활", "기숙", "사당동원룸"}


def _load_cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(c: dict) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(c, ensure_ascii=False, indent=0), encoding="utf-8")


def geocode(http: Http, address: str) -> dict | None:
    """Return {lat, lon, gu, precision: 'building'|'coarse', provider}.

    Kakao Local (building-level) when KAKAO_REST_API_KEY is set; otherwise Nominatim,
    whose Korean results are often road/dong centroids → precision 'coarse'.
    """
    if not address:
        return None
    cache = _load_cache()
    if address in cache:
        return cache[address]
    res = None
    key = os.environ.get("KAKAO_REST_API_KEY")
    try:
        if key:
            r = http.get("https://dapi.kakao.com/v2/local/search/address.json",
                         params={"query": address}, headers={"Authorization": f"KakaoAK {key}"}).json()
            docs = r.get("documents") or []
            if docs:
                d = docs[0]
                gu = (d.get("address") or d.get("road_address") or {}).get("region_2depth_name")
                res = {"lat": float(d["y"]), "lon": float(d["x"]), "gu": gu,
                       "precision": "building", "provider": "kakao"}
        if res is None:
            r = http.get("https://nominatim.openstreetmap.org/search",
                         params={"q": address, "format": "jsonv2", "countrycodes": "kr", "limit": 1,
                                 "addressdetails": 1}).json()
            if r:
                d = r[0]
                a = d.get("address", {})
                res = {"lat": float(d["lat"]), "lon": float(d["lon"]),
                       "gu": a.get("borough") or a.get("city_district"),
                       "precision": "building" if d.get("type") in _PRECISE_TYPES else "coarse",
                       "provider": "nominatim"}
    except SourceUnavailable:
        return None
    cache[address] = res
    _save_cache(cache)
    return res
