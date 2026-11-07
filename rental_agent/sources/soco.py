"""청년안심주택(soco.seoul.go.kr) 모집공고 — list JSON, detail page, PDF attachments.

청년안심주택에는 신혼부부 공급분이 있다:
  optn2 == "1" → 공공임대(SH 공급, 신혼부부Ⅰ/Ⅱ 등)
  optn2 == "2" → 민간임대(공공지원민간임대, 특별/일반공급)
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from ..http import Http
from ..models import Attachment, Notice

BASE = "https://soco.seoul.go.kr"
LIST_JSON = BASE + "/youth/pgm/home/yohome/bbsListJson.json"
VIEW = BASE + "/youth/bbs/BMSR00015/view.do"


def _d(s: str | None) -> date | None:
    if not s:
        return None
    m = re.search(r"(\d{4})[-.](\d{1,2})[-.](\d{1,2})", s)
    return date(int(m[1]), int(m[2]), int(m[3])) if m else None


def fetch_list(http: Http, pages: int = 2) -> dict[str, Notice]:
    out: dict[str, Notice] = {}
    for p in range(1, pages + 1):
        data = http.post(LIST_JSON, data={"bbsId": "BMSR00015", "pageIndex": p, "searchAdresGu": "",
                                          "searchCondition": "", "searchKeyword": "",
                                          "optn2": "", "optn5": ""}).json()
        for r in data.get("resultList", []):
            bid = str(r.get("boardId"))
            kind = {"1": "공공", "2": "민간"}.get(str(r.get("optn2")), "?")
            rnd = {"1": "최초", "2": "추가"}.get(str(r.get("optn5")), "")
            n = Notice(uid=f"soco:{bid}", source="soco",
                       operator="SH(청년안심 공공)" if kind == "공공" else "민간(청년안심)",
                       title=r.get("nttSj", "").strip(), category=f"청년안심주택 {kind}임대 {rnd}".strip(),
                       region="서울특별시", posted=_d(r.get("optn1")), deadline=_d(r.get("optn4")),
                       url=f"{VIEW}?boardId={bid}&menuNo=400008")
            n.notes.append(f"사업자: {r.get('optn3')}")
            out[n.uid] = n
        if p >= int(data.get("pagingInfo", {}).get("totPage", 1)):
            break
    return out


def fetch_detail(http: Http, n: Notice) -> Notice:
    html = http.get(n.url).text
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text(" ", strip=True)
    m = re.search(r"카테고리\s+(\S+구)", text)
    if m:
        n.district = m.group(1)
    seen = set()
    for a in soup.find_all("a", href=True):
        h = a["href"]
        if "fileDown.do" in h and h not in seen:
            seen.add(h)
            name = a.get_text(" ", strip=True) or "attachment"
            n.attachments.append(Attachment(name=name, url=BASE + h if h.startswith("/") else h))
    n.detail_fetched = True
    return n
