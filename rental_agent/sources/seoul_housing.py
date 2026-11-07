"""서울주거포털(housing.seoul.go.kr) — SH·LH 공공임대 공고 목록 미러.

Reachable from overseas runners (LH/SH originals are geo-blocked there).
List-level fields only; detail/attachments live on i-sh.co.kr / apply.lh.or.kr.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date

from bs4 import BeautifulSoup

from ..http import Http
from ..models import Notice

BASE = "https://housing.seoul.go.kr"
SH_LIST = BASE + "/site/main/sh/publicLease/list"
LH_LIST = BASE + "/site/main/lh/publicLease/list"

# 서울주거포털 정책 코드 (페이지의 policyId select에서 확인, 2026-11-07)
POLICY_NAMES = {
    "P00029": "국민임대",
    "P00032": "행복주택(신혼부부·한부모가족)",
    "P00035": "장기전세주택Ⅰ",
    "P00036": "장기전세주택Ⅱ(아파트형 미리내집)",
    "P00040": "매입임대(신혼·신생아Ⅰ)",
    "P00041": "매입임대(신혼·신생아Ⅱ)/일반주택형 미리내집",
    "P00045": "전세임대(신혼신생아Ⅰ)",
    "P00046": "전세임대(신혼신생아Ⅱ)",
    "P00047": "전세임대형 든든주택",
    "P00051": "장기안심(신혼부부 특별공급-미리내집 연계형)",
    "P00054": "청년안심주택(공공임대)-신혼부부Ⅰ",
    "P00055": "청년안심주택(공공임대)-신혼부부Ⅱ",
    "P00059": "신혼희망타운",
}
SH_POLICIES = ["P00029", "P00032", "P00035", "P00036", "P00040", "P00041", "P00045",
               "P00046", "P00047", "P00051", "P00054", "P00055"]
LH_POLICIES = ["P00029", "P00032", "P00040", "P00041", "P00045", "P00046", "P00047", "P00059"]


def _d(s: str | None) -> date | None:
    if not s:
        return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    return date(int(m[1]), int(m[2]), int(m[3])) if m else None


def _rows(html: str):
    soup = BeautifulSoup(html, "lxml")
    t = soup.find("table")
    if not t:
        return
    for tr in t.find_all("tr")[1:]:
        tds = tr.find_all("td")
        if len(tds) < 6:
            continue
        a = tr.find("a", href=True)
        yield [td.get_text(" ", strip=True) for td in tds], (a["href"] if a else None)


def _sh_notice(cells: list[str], href: str | None) -> Notice | None:
    # 번호 | 청약유형 | 공고명 | 공고게시일 | 발표일 | 모집상태 | 담당부서 | 링크
    seq = None
    if href:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
        seq = (q.get("seq") or [None])[0]
    if not seq:
        return None
    return Notice(uid=f"sh:{seq}", source="seoul_housing_sh", operator="SH",
                  title=cells[2], category=cells[1], region="서울특별시",
                  posted=_d(cells[3]), announce=_d(cells[4]), status=cells[5] or None,
                  url=href)


def _lh_notice(cells: list[str], href: str | None) -> Notice | None:
    # 번호 | 공고 세부유형명 | 공고명 | 지역 | 공고게시일 | 마감일 | 상태 | 링크
    pan = None
    if href:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
        pan = (q.get("panId") or [None])[0]
    if not pan:
        return None
    return Notice(uid=f"lh:{pan}", source="seoul_housing_lh", operator="LH",
                  title=cells[2], category=cells[1], region=cells[3] or None,
                  posted=_d(cells[4]), deadline=_d(cells[5]), status=cells[6] or None,
                  url=href)


def fetch_sh(http: Http, pages: int = 3) -> dict[str, Notice]:
    out: dict[str, Notice] = {}
    for cp in range(1, pages + 1):
        html = http.get(SH_LIST, params={"cp": cp, "supplyType": "publicLease"}).text
        n_before = len(out)
        for cells, href in _rows(html):
            n = _sh_notice(cells, href)
            if n:
                out[n.uid] = n
        if len(out) == n_before:
            break
    # tag with policy codes (first page per policy is enough for recent notices)
    for pid in SH_POLICIES:
        html = http.get(SH_LIST, params={"cp": 1, "supplyType": "publicLease", "policyId": pid}).text
        for cells, href in _rows(html):
            n = _sh_notice(cells, href)
            if not n:
                continue
            out.setdefault(n.uid, n)
            if pid not in out[n.uid].policy_ids:
                out[n.uid].policy_ids.append(pid)
    return out


def fetch_lh(http: Http, regions: list[str], pages: int = 2) -> dict[str, Notice]:
    out: dict[str, Notice] = {}
    for region in regions:
        for cp in range(1, pages + 1):
            html = http.get(LH_LIST, params={"cp": cp, "supplyType": "publicLease", "cnpCdNm": region}).text
            n_before = len(out)
            for cells, href in _rows(html):
                n = _lh_notice(cells, href)
                if n:
                    out[n.uid] = n
            if len(out) == n_before:
                break
        for pid in LH_POLICIES:
            html = http.get(LH_LIST, params={"cp": 1, "supplyType": "publicLease",
                                             "cnpCdNm": region, "policyId": pid}).text
            for cells, href in _rows(html):
                n = _lh_notice(cells, href)
                if not n:
                    continue
                out.setdefault(n.uid, n)
                if pid not in out[n.uid].policy_ids:
                    out[n.uid].policy_ids.append(pid)
    return out
