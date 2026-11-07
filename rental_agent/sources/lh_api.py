"""LH 공공데이터포털 API (국내 IP + 인증키 LH_API_KEY 필요).

Endpoints (data.go.kr 15058476 '한국토지주택공사_분양임대공고문 조회 서비스'):
  목록   /B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1        → [{dsSch}, {dsList:[...]}]
  상세   /B552555/lhLeaseNoticeDtlInfo1/getLeaseNoticeDtlInfo1   → dsSbd(단지), dsAhflInfo/dsSbdAhfl(첨부)
  공급   /B552555/lhLeaseNoticeSplInfo1/getLeaseNoticeSplInfo1   → dsList01(주택형별), dsList01Nm(열 이름)
Field names cross-checked against several public open-source clients (2026-11).
Response shapes vary (list of dicts / dict) → `_ds()` searches both.
"""
from __future__ import annotations

import re
from datetime import date

from ..geo import districts_in_text
from ..http import Http
from ..models import Attachment, Notice, RentOption, Unit

BASE = "https://apis.data.go.kr/B552555"
LIST = BASE + "/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1"
DETAIL = BASE + "/lhLeaseNoticeDtlInfo1/getLeaseNoticeDtlInfo1"
SUPPLY = BASE + "/lhLeaseNoticeSplInfo1/getLeaseNoticeSplInfo1"
REGION_CODE = {"서울특별시": "11", "경기도": "41", "인천광역시": "28"}
UPP_TYPES = ("06", "13", "39")          # 임대주택, 주거복지, 신혼희망타운
OPEN_STATUSES = ("공고중", "접수중", "정정공고중")


def _ds(js, key: str) -> list[dict]:
    if isinstance(js, list):
        for it in js:
            if isinstance(it, dict) and key in it:
                return it.get(key) or []
        return []
    if isinstance(js, dict):
        v = js.get(key)
        if v is not None:
            return v or []
        for it in js.values():                      # nested envelope
            if isinstance(it, (list, dict)):
                got = _ds(it, key)
                if got:
                    return got
    return []


def _d(s: str | None) -> date | None:
    m = re.search(r"(\d{4})[.\-]?(\d{2})[.\-]?(\d{2})", s or "")
    return date(int(m[1]), int(m[2]), int(m[3])) if m else None


def fetch_list(http: Http, key: str, regions: list[str], pages: int = 2, page_size: int = 50) -> dict[str, Notice]:
    out: dict[str, Notice] = {}
    for region in regions:
        for upp in UPP_TYPES:
            for status in OPEN_STATUSES:
                for p in range(1, pages + 1):
                    js = http.get(LIST, params={"serviceKey": key, "PG_SZ": page_size, "PAGE": p,
                                                "UPP_AIS_TP_CD": upp, "PAN_SS": status,
                                                "CNP_CD": REGION_CODE.get(region, "")}).json()
                    items = _ds(js, "dsList")
                    for it in items:
                        if it.get("CNP_CD_NM") and region not in it.get("CNP_CD_NM", "") \
                                and it.get("CNP_CD_NM") not in region:
                            continue
                        pid = str(it.get("PAN_ID", "")).strip()
                        if not pid:
                            continue
                        n = Notice(uid=f"lh:{pid}", source="lh_api", operator="LH", title=it.get("PAN_NM", "").strip(),
                                   category=it.get("AIS_TP_CD_NM"), region=it.get("CNP_CD_NM") or region,
                                   posted=_d(it.get("PAN_NT_ST_DT") or it.get("PAN_DT")), deadline=_d(it.get("CLSG_DT")),
                                   status=it.get("PAN_SS"), url=it.get("DTL_URL"))
                        n.extra = {k: str(it.get(k, "")) for k in ("SPL_INF_TP_CD", "CCR_CNNT_SYS_DS_CD",
                                                                   "UPP_AIS_TP_CD", "AIS_TP_CD", "PAN_ID")}
                        out[n.uid] = n
                    if len(items) < page_size:
                        break
    return out


def _params(key: str, n: Notice) -> dict:
    e = n.extra
    return {"serviceKey": key, "SPL_INF_TP_CD": e.get("SPL_INF_TP_CD", ""), "CCR_CNNT_SYS_DS_CD": e.get("CCR_CNNT_SYS_DS_CD", ""),
            "PAN_ID": e.get("PAN_ID", ""), "UPP_AIS_TP_CD": e.get("UPP_AIS_TP_CD", ""), "AIS_TP_CD": e.get("AIS_TP_CD", "")}


def _won(v) -> int | None:
    s = re.sub(r"[^\d]", "", str(v or ""))
    return int(s) if s else None


def fetch_detail(http: Http, key: str, n: Notice) -> None:
    """단지 목록·첨부(dsAhflInfo) + 공급정보(dsList01) → n.units / n.attachments."""
    js = http.get(DETAIL, params=_params(key, n)).json()
    for a in _ds(js, "dsAhflInfo") + _ds(js, "dsSbdAhfl"):
        url = a.get("AHFL_URL")
        if url and url not in {x.url for x in n.attachments}:
            n.attachments.append(Attachment(name=a.get("CMN_AHFL_NM") or "attachment", url=url,
                                            kind=a.get("SL_PAN_AHFL_DS_CD_NM")))
    complexes = {}
    for sb in _ds(js, "dsSbd"):
        name = (sb.get("LCC_NT_NM") or "").strip()
        addr = " ".join(x for x in (sb.get("LGDN_ADR"), sb.get("LGDN_DTL_ADR")) if x).strip() or None
        complexes[name] = addr
    try:
        sj = http.get(SUPPLY, params=_params(key, n)).json()
        rows = _ds(sj, "dsList01") or _ds(sj, "dsList")
        names = (_ds(sj, "dsList01Nm") or [{}])[0]
    except Exception:
        rows, names = [], {}
    label = {k: str(v) for k, v in names.items()} if isinstance(names, dict) else {}

    def col(*keys):
        for code, lab in label.items():
            if any(k in lab for k in keys):
                return code
        return None

    c_cplx, c_area = col("단지"), col("전용")
    c_type, c_cnt = col("주택형", "형별"), col("세대수", "공급호수", "호수")
    c_dep, c_mon = col("보증금"), col("월임대료", "임대료")
    for r in rows:
        cname = str(r.get(c_cplx, "")).strip() if c_cplx else ""
        addr = complexes.get(cname) or (next(iter(complexes.values())) if len(complexes) == 1 else None)
        try:
            area = float(str(r.get(c_area, "")).replace(",", "")) if c_area else None
        except ValueError:
            area = None
        u = Unit(complex_name=cname or (next(iter(complexes)) if len(complexes) == 1 else None), address=addr,
                 unit_type=str(r.get(c_type, "")).strip() or None if c_type else None, exclusive_area_m2=area,
                 count=_won(r.get(c_cnt)) if c_cnt else None, target_group="신혼부부(공고 전체)")
        dep, mon = (_won(r.get(c_dep)) if c_dep else None), (_won(r.get(c_mon)) if c_mon else None)
        if dep:
            u.options.append(RentOption(deposit=dep, monthly=mon or 0))
        ds = districts_in_text(addr or cname)
        u.district = ds[0] if len(ds) == 1 else None
        n.units.append(u)
    if not rows and complexes:                         # 공급정보 없음 → 단지 위치만
        for cname, addr in complexes.items():
            ds = districts_in_text(addr or cname)
            n.units.append(Unit(complex_name=cname or None, address=addr, district=ds[0] if len(ds) == 1 else None))
    n.detail_fetched = True
