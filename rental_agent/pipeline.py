"""collect → classify → state merge → details (reachable sources) → units → geo → eligibility → score."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path

from .classify import classify
from .eligibility import evaluate_roles
from .extract import EXTRACT_VERSION, conversion_rule, extract_units
from .geo import districts_in_text, geocode
from .http import Http, SourceUnavailable
from .models import Evaluation, Notice, Preferences, Profile, Unit
from .scoring import ELIG_S, convert_option, s_area, s_cost, s_location, s_rooms, s_station, score, unit_station
from . import env
from .sources import lh_api, lh_site, seoul_housing, sh_site, soco

ROOT = Path(__file__).resolve().parent.parent
OPEN_WORDS = ("모집중", "공고중", "접수중", "정정공고중", "상담요청")
NEWLYWED_PROGRAMS = {"mirinae_apt", "mirinae_house", "long_jeonse", "happy", "happy_nhtown", "national",
                     "integrated", "buy_nw1", "buy_nw2", "jeonse_nw1", "jeonse_nw2", "ddeun", "custom_nw",
                     "long_safe_nw", "youth_safe_public", "youth_safe_private", "general_buy", "unknown"}


def is_open(n: Notice, today: date) -> bool:
    if n.source == "soco":
        return n.deadline is not None and n.deadline >= today
    if n.deadline and n.deadline < today:
        return False
    return any(w in (n.status or "") for w in OPEN_WORDS)


def _state_path() -> Path:
    return ROOT / "data" / "state.json"


def load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except Exception:
        return {"notices": {}, "runs": []}


def save_state(st: dict) -> None:
    _state_path().write_text(json.dumps(st, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _sig(n: Notice) -> str:
    return hashlib.sha1(f"{n.title}|{n.status}|{n.deadline}|{n.announce}".encode()).hexdigest()[:12]


def lh_key() -> str | None:
    import urllib.parse
    k = env.get("LH_API_KEY")
    return urllib.parse.unquote(k) if k and "%" in k else k     # 'Encoding' 키를 넣어도 동작


def detect_mode(http: Http) -> str:
    """'kr' if LH originals are reachable (국내 IP), else 'cloud'. SH works in both modes."""
    m = (env.get("RUN_MODE") or "auto").lower()
    if m in ("kr", "cloud"):
        return m
    try:
        r = http.s.get("https://apply.lh.or.kr/lhapply/main.do", timeout=15)
        return "kr" if (r.status_code == 200 and len(r.content) > 2000) else "cloud"   # 해외 IP → 263B 임시페이지
    except Exception:
        return "cloud"


def collect(http: Http, prefs: Preferences, first_run: bool, mode: str = "cloud") -> tuple[dict[str, Notice], dict[str, str]]:
    status: dict[str, str] = {}
    out: dict[str, Notice] = {}
    key = lh_key()
    jobs = [("서울주거포털-SH", lambda: seoul_housing.fetch_sh(http, pages=9 if first_run else 3))]
    if mode == "kr" and key:
        jobs.append(("LH-API", lambda: lh_api.fetch_list(http, key, prefs.include_regions)))
    else:
        jobs.append(("서울주거포털-LH", lambda: seoul_housing.fetch_lh(http, prefs.include_regions, pages=4 if first_run else 2)))
    jobs.append(("청년안심주택", lambda: soco.fetch_list(http, pages=5 if first_run else 2)))
    for name, fn in jobs:
        try:
            got = fn()
            out.update(got)
            # 0 rows from a list page that always has rows ⇒ layout drift, not "no notices"
            status[name] = f"OK ({len(got)})" if got else "WARN: 0건 — 페이지 구조 변경 가능성(파서 점검)"
        except SourceUnavailable as e:
            status[name] = f"FAIL: {e}"
        except Exception as e:  # parsing drift → surface, don't crash the run
            status[name] = f"ERROR: {type(e).__name__}: {e}"
    return out, status


def _cache_dir(uid: str) -> Path:
    p = ROOT / "data" / "cache" / uid.replace(":", "_")
    p.mkdir(parents=True, exist_ok=True)
    return p


MIXED_GROUP_PROGRAMS = {"happy", "national", "integrated", "youth_safe_public", "youth_safe_private"}


def _load_cached(n: Notice, cd: Path) -> bool:
    meta = cd / "units.json"
    if not meta.exists():
        return False
    d = json.loads(meta.read_text(encoding="utf-8"))
    if d.get("v") != EXTRACT_VERSION:          # 추출기 개선 후 → 다시 추출
        return False
    n.district = n.district or d.get("district")
    n.units = [Unit(**u) for u in d.get("units", [])]
    n.notes += d.get("notes", [])
    n.extra.update(d.get("extra", {}))
    n.detail_fetched = True
    return True


_SITE_RE = re.compile(r"(?:주택\s*위치|소\s*재\s*지|단지\s*위치)\s*[:：]?\s*서울(?:특별)?시\s*([가-힣]{1,3}구)")


def site_gu(n: Notice, text: str) -> None:
    """공고문의 '주택위치: 서울특별시 OO구 …'를 사이트 분류(카테고리)보다 우선한다."""
    m = _SITE_RE.search(text or "")
    if not m:
        return
    gu = m.group(1)
    if n.district and n.district != gu:
        n.notes.append(f"자치구: 공고문 주택위치 기준 {gu} (사이트 분류 {n.district}와 다름)")
    n.district = gu


def _extract_all(n: Notice, cd: Path) -> None:
    all_rows = n.program not in MIXED_GROUP_PROGRAMS        # 신혼 전용 공고는 표의 모든 행이 대상
    units: list[Unit] = list(n.units)
    for i, a in enumerate(n.attachments):
        f = Path(a.local_path) if a.local_path else None
        if f is None or not f.exists() or a.kind == "preview-html":
            continue
        try:
            us, text = extract_units(str(f), all_rows=all_rows, title=n.title)
            (cd / f"att{i}.txt").write_text(text, encoding="utf-8")
            units.extend(us)
            if n.source == "soco":
                site_gu(n, text)
            rule = conversion_rule(text)
            if rule and "conv_rate" not in n.extra:
                n.extra["conv_rate"] = str(rule["rate"])
                if rule.get("max_ratio"):
                    n.extra["conv_ratio"] = str(rule["max_ratio"])
                if "서울리츠" in text:
                    n.notes.append("서울리츠 소유 단지는 월세→보증금 전환 한도 20%")
        except Exception as e:
            n.notes.append(f"첨부 추출 실패({a.name}): {type(e).__name__}")
    n.units = units


def _download(http: Http, n: Notice, cd: Path, want) -> None:
    for i, a in enumerate(n.attachments):
        if a.local_path or not want(a):
            continue
        ext = Path(a.name).suffix.lower() or ".bin"
        f = cd / f"att{i}{ext}"
        if not f.exists():
            f.write_bytes(http.get(a.url).content)
        a.local_path = str(f)


def enrich(http: Http, n: Notice, mode: str) -> None:
    cd = _cache_dir(n.uid)
    if _load_cached(n, cd):
        return
    if n.source == "soco":
        soco.fetch_detail(http, n)
        _download(http, n, cd, lambda a: a.name.lower().endswith((".pdf", ".xlsx", ".hwp")))
    elif n.source == "lh_api":
        lh_api.fetch_detail(http, lh_key(), n)
        if not any(u.options for u in n.units):             # 공급정보 API에 금액이 없으면 첨부로 보완
            _download(http, n, cd, lambda a: any(k in (a.kind or "") + a.name for k in ("PDF", "pdf", "주택", "목록", "내역", "xlsx")))
    elif n.source == "seoul_housing_sh":
        n.notes += sh_site.fetch_detail(http, n, cd)
    elif n.source == "seoul_housing_lh" and mode == "kr":
        n.notes += lh_site.fetch_detail(http, n, cd)
    else:
        return
    _extract_all(n, cd)
    (cd / "units.json").write_text(json.dumps({"v": EXTRACT_VERSION, "district": n.district, "units": [u.model_dump() for u in n.units],
                                               "notes": n.notes, "extra": n.extra}, ensure_ascii=False, indent=1), encoding="utf-8")


def locate_units(http: Http, n: Notice, prefs: Preferences, geocode_budget: list[int]) -> None:
    for u in n.units:
        if not u.district:
            ds = districts_in_text(u.address or "") or ([n.district] if n.district else [])
            u.district = ds[0] if len(ds) == 1 else None
        if u.lat is None and u.address and geocode_budget[0] > 0 and n.program not in ("youth_safe_public", "youth_safe_private"):
            geocode_budget[0] -= 1
            g = geocode(http, u.address if "서울" in u.address else "서울특별시 " + u.address)
            if g and g.get("precision") == "building":
                u.lat, u.lon = g["lat"], g["lon"]
        unit_station(u, n, prefs)


def apply_conversion(n: Notice, prog: dict | None, prefs: Preferences) -> None:
    """월세→보증금 전환이 가능하면 월세를 최대한 낮춘 옵션을 추가(자금 한도 내)."""
    if prefs.budget.equity is None or not n.units:
        return
    default = (prog or {}).get("conversion") or {}
    rate = float(n.extra.get("conv_rate") or default.get("rate") or 0)
    ratio = float(n.extra.get("conv_ratio") or default.get("max_ratio") or 0)
    if not rate or not ratio:
        return
    for u in n.units:
        if any(o.converted for o in u.options):
            continue
        u.options += [c for c in (convert_option(o, ratio, rate, prefs) for o in list(u.options)) if c]


def program_for(n: Notice, rules: dict) -> dict | None:
    """사업 규칙 + 운영기관별 차이(scheme_by_operator: 예) LH 행복주택은 배점 없이 추첨)."""
    prog = (rules.get("programs") or {}).get(n.program or "", None)
    if prog:
        for op, sch in (prog.get("scheme_by_operator") or {}).items():
            if (n.operator or "").startswith(op):
                return {**prog, "scheme": sch}
    return prog


def _base_title(t: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"[\[(]\s*(정정|변경|재)\s*공고\s*[\])]", "", t))


def superseded(notices: list[Notice], evals: dict) -> None:
    """정정공고가 있으면 같은 제목의 원공고는 제외(같은 내용이 두 번 추천되지 않게)."""
    fixed = {_base_title(n.title) for n in notices if re.search(r"정정\s*공고", n.title)}
    for n in notices:
        e = evals.get(n.uid)
        if e and not e.excluded_reason and not re.search(r"정정\s*공고", n.title) and _base_title(n.title) in fixed:
            e.excluded_reason = "정정공고로 대체"


def evaluate_notice(n: Notice, profile: Profile, prefs: Preferences, rules: dict, today: date) -> Evaluation:
    prog = program_for(n, rules)
    apply_conversion(n, prog, prefs)
    flags: list[str] = []
    role = role_note = None
    if prog is None:
        elig, checks = "UNKNOWN", []
        flags.append("사업 유형 규칙 미등록")
    else:   # 나·배우자 각각 신청자로 판정 → 유리한 명의의 결과 사용
        elig, checks, role, role_note = evaluate_roles(profile, prog, rules, n.posted or today, district=n.district)
    excluded = None
    if n.program in ("not_newlywed", "exclude_sale"):
        excluded = "신혼부부 대상 아님/분양"
    elif n.region and n.region not in prefs.include_regions:
        excluded = f"지역 {n.region}"
    elif n.region and n.region != "서울특별시" and prefs.include_cities \
            and not any(c in n.title for c in prefs.include_cities):
        excluded = f"지역 {n.region}(관심 시 아님)"
    elif n.program == "youth_safe_private" and not prefs.include_private_youth_safe:
        excluded = "공공지원민간임대 제외 설정"
    elif elig == "FAIL":
        excluded = "자격 불충족: " + "; ".join(c.item for c in checks if c.status == "FAIL")

    candidates = [u for u in n.units] or [None]
    best = None
    for u in candidates:
        d = (u.district if u else None) or n.district
        comp = {
            "eligibility": ELIG_S[elig],
            "location": s_location(d, n.citywide and u is None, prefs),
            "station": s_station(u, prefs),
            "area": s_area(u, prefs),
            "rooms": s_rooms(u, prefs),
            "cost": s_cost(u, prefs)[0],
            "program": float((prefs.program_priority or {}).get(n.program or "", 0.5)),
        }
        sc = score(comp, prefs)
        if prefs.hard_exclude_districts and d in prefs.excluded_districts:
            sc = min(sc, 20.0)
        if best is None or sc > best[0]:
            best = (sc, comp, u)
    sc, comp, u = best
    d = (u.district if u else None) or n.district
    if d and d in prefs.excluded_districts and prefs.hard_exclude_districts and not excluded and n.units:
        if all((x.district or n.district) in prefs.excluded_districts for x in n.units):
            excluded = f"제외 자치구 {d}"
    elif d and d in prefs.excluded_districts and prefs.hard_exclude_districts and not excluded and not n.units:
        excluded = f"제외 자치구 {d}"
    if n.source == "soco" and n.detail_fetched and not n.units:
        flags.append("공고문에서 신혼부부 공급 세대 미검출(청년 전용 추가모집일 가능성)")
        sc = min(sc, 45.0)
    if n.deadline and 0 <= (n.deadline - today).days <= prefs.deadline_alert_days:
        flags.append(f"마감 D-{(n.deadline - today).days}")
    if n.citywide and not n.units:
        flags.append("서울 전역 공고: 세대 목록은 원문(SH/LH) 확인 필요")
    if u and u.exclusive_area_m2 and u.exclusive_area_m2 < prefs.min_area_m2:
        flags.append(f"전용 {u.exclusive_area_m2}㎡ < {prefs.min_area_m2}㎡")
    return Evaluation(uid=n.uid, eligibility=elig, checks=checks, fit_score=sc, components=comp,
                      flags=flags, best_unit=u, excluded_reason=excluded, applicant_role=role, role_note=role_note)


def run(profile: Profile, prefs: Preferences, rules: dict, today: date | None = None,
        fetch_details: bool = True, max_details: int = 25) -> dict:
    today = today or date.today()
    http = Http()
    st = load_state()
    first_run = not st["notices"]
    mode = detect_mode(http)
    notices, src_status = collect(http, prefs, first_run, mode)
    for n in notices.values():
        classify(n)

    new, changed = [], []
    for uid, n in notices.items():
        rec = st["notices"].get(uid)
        sig = _sig(n)
        if rec is None:
            new.append(uid)
            st["notices"][uid] = {"first_seen": str(today), "title": n.title, "sig": sig}
        elif rec.get("sig") != sig:
            changed.append(uid)
            rec["sig"] = sig
        st["notices"][uid].update(last_seen=str(today), posted=str(n.posted) if n.posted else None,
                                  program=n.program, operator=n.operator, district=n.district)

    open_rel = [n for n in notices.values() if is_open(n, today) and n.program in NEWLYWED_PROGRAMS]
    geobudget = [400 if env.get("KAKAO_REST_API_KEY") else 40]
    if fetch_details:
        det = [n for n in open_rel
               if (n.source == "soco" and (prefs.include_private_youth_safe or n.program == "youth_safe_public"))
               or (n.source == "seoul_housing_sh" and n.program != "unknown")
               or (mode == "kr" and n.source in ("lh_api", "seoul_housing_lh") and n.program != "unknown")]
        for n in det[:max_details]:
            try:
                enrich(http, n, mode)
            except SourceUnavailable as e:
                n.notes.append(f"상세 수집 실패: {e}")
            except Exception as e:
                n.notes.append(f"상세 처리 오류: {type(e).__name__}: {e}")
            locate_units(http, n, prefs, geobudget)
    for n in open_rel:
        if n.source != "soco" and n.citywide and not n.units:
            n.detail_blocked = mode != "kr"

    evals = {n.uid: evaluate_notice(n, profile, prefs, rules, today) for n in open_rel}
    superseded(open_rel, evals)
    st["runs"].append({"at": datetime.now().isoformat(timespec="seconds"), "sources": src_status,
                       "n_notices": len(notices), "n_open_relevant": len(open_rel), "new": len(new)})
    st["runs"] = st["runs"][-60:]
    save_state(st)
    return {"today": today, "mode": mode, "sources": src_status, "notices": notices, "open": open_rel, "state": st,
            "evals": evals, "new": set(new), "changed": set(changed), "first_run": first_run}
