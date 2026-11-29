"""공고 첨부(PDF/HWP/XLSX) → 신혼부부 공급 세대(Unit) 추출.

Layout-based, deterministic (no LLM):
  1. Tables: pdfplumber.find_tables() per page (PDF) / openpyxl rows (XLSX).
  2. Header rows = rows before the first *data row* (≥2 comma-formatted numbers).
     Column labels = vertical concatenation of header cells, forward-filled across merged cells.
  3. Column roles by label: 자치구 / 단지 / 면적(전용·공급유형·주택형) / 계층(공급구분·신청자격) /
     호수 / 보증금(전세금) / 월임대료 (계약금·잔금 열은 무시).
  4. Data rows: a row with area, group or complex starts a new unit; otherwise it adds a rent
     option to the current unit (e.g. 임대료 구분 A/B, 소득있음/없음 rows). Complex/district
     forward-fill; merged first-column cells (자치구·단지명) are read from the page band
     between horizontal rules.
  5. Money scale from labels/page text (천원·만원·원), sanity-bounded; 전세 tables → monthly 0.
Filter: keep rows whose 계층 mentions 신혼, or every row when `all_rows` (신혼 전용 공고).
"""
from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path
from typing import Iterable

import pdfplumber

from .models import RentOption, Unit

# 추출 로직이 바뀌면 올린다 → 캐시된 units.json을 버리고 첨부에서 다시 추출
EXTRACT_VERSION = 2

AREA_DEC = re.compile(r"(?<![\d.])(\d{2,3}\.\d{1,2})(?![\d.])")
AREA_TYPE = re.compile(r"^(\d{2,3})\s*([A-Za-z]{0,2})(?:형)?(?:\s*\(.*\))?$")
INT_RE = re.compile(r"^\d{1,4}$")
NUM_RE = re.compile(r"^-?[\d,]+$")
DEC_RE = re.compile(r"^\d{1,3}\.\d{1,2}$")
MONEY_RE = re.compile(r"^\d{1,3}(,\d{3})+$")
NEWLYWED_RE = re.compile(r"신\s*혼")
GROUP_RE = re.compile(r"신\s*혼|청\s*년|고\s*령|대학생|주거\s*급여|한부모|일\s*반\s*(공급)?$|수급")
ADDR_RE = re.compile(r"((?:서울(?:특별)?시\s*)?[가-힣]+구\s+[가-힣0-9]+(?:동|로|길|가)\s*(?:산\s*)?[\d\-]+(?:번지)?)")
SEOUL_GU_RE = re.compile(r"(종로|중|용산|성동|광진|동대문|중랑|성북|강북|도봉|노원|은평|서대문|마포|양천|강서|구로|금천|영등포|동작|관악|서초|강남|송파|강동)\s*구")


def _clean(c) -> str:
    return re.sub(r"\s+", " ", ("" if c is None else str(c)).replace("\n", " ")).strip()


def _num(s: str) -> int | None:
    s = (s or "").replace(" ", "")
    if not NUM_RE.match(s):
        return None
    try:
        return int(s.replace(",", ""))
    except ValueError:
        return None


def _num_dec(s: str) -> float | None:
    """'58.2' 같은 소수(만원 단위 월임대료). 정수는 _num."""
    s = (s or "").replace(" ", "").replace(",", "")
    return float(s) if DEC_RE.match(s) else None


def _scale_hint(text: str) -> str | None:
    m = re.search(r"단위\s*[:：]?\s*(천\s*원|만\s*원|원)", text or "")
    return re.sub(r"\s", "", m.group(1)) if m else None


def _labels(header_rows: list[list[str]]) -> list[str]:
    ncol = max(len(r) for r in header_rows)
    grid = [r + [""] * (ncol - len(r)) for r in header_rows]
    for r in grid:                          # forward-fill merged header cells horizontally
        last = ""
        for j in range(ncol):
            if r[j]:
                last = r[j]
            elif last and any(k in last for k in ("보증금", "임대조건", "임대료", "호수", "전세금", "계약면적")):
                r[j] = last
    return [" ".join(dict.fromkeys(g[j] for g in grid if g[j])) for j in range(ncol)]


def _money_kind(lab: str) -> str | None:
    if not lab or any(k in lab for k in ("계약금", "잔금", "호수", "세대수", "면적", "전용", "평면")):
        return None
    if "소득" in lab and not any(k in lab for k in ("보증금", "임대료", "전세금")):
        return None                                   # 소득 기준표
    last = lab.split()[-1]
    if "임대료" in last or ("임대료" in lab and "월" in lab and "보증금" not in last):
        return "monthly"
    if "보증금" in lab or "전세금" in lab or "전세 금" in lab:
        return "deposit"
    if "임대료" in lab:
        return "monthly"
    return None


def _to_won(v: int, kind: str, label: str, page_scale: str | None) -> int | None:
    lab = label.replace(" ", "")
    lab_scale = "천원" if "천원" in lab else "만원" if "만원" in lab else ("원" if "(원)" in lab else None)
    scale = lab_scale or page_scale
    if kind == "deposit":
        won = v if v >= 1_000_000 else v * (1_000 if scale == "천원" else 10_000)
        return won if 3_000_000 <= won <= 1_500_000_000 else None
    won = v if v >= 10_000 else v * (1_000 if scale == "천원" else 10_000)
    return won if 0 <= won <= 5_000_000 else None


def _opt_label(dep_lab: str, tier: str | None) -> str | None:
    pct = re.search(r"보증금\s*(\d{2})%", dep_lab or "")
    if pct:
        return f"보증금{pct.group(1)}%"
    if tier:
        return f"임대료구분 {tier}"
    grp = re.search(r"(소득[^임]*?)(?:임대보증금|보증금|$)", dep_lab or "")   # e.g. '소득 50%이하 및 자산기준 충족'
    return grp.group(1).strip()[:30] if grp and "%" in grp.group(1) else None


def _col_roles(labels: list[str]) -> dict:
    roles = {"dist": None, "cplx": None, "addr": None, "group": None, "count": None, "area": [], "area_dec": []}
    for j, lab in enumerate(labels):
        l = lab.replace(" ", "")
        if roles["dist"] is None and ("자치구" in l or l in ("지역", "구")):
            roles["dist"] = j
        elif roles.get("addr") is None and any(k in l for k in ("주소", "소재지", "위치")) and "단지" not in l:
            roles["addr"] = j
        elif roles["cplx"] is None and "단지" in l:
            roles["cplx"] = j
        elif any(k in l for k in ("전용", "주거전용")):
            roles["area_dec"].append(j)
            roles["area"].append(j)
        elif any(k in l for k in ("공급유형(㎡", "공급형", "주택형", "타입", "면적", "㎡", "m2", "평면유형")):
            roles["area"].append(j)
        elif roles["group"] is None and any(k in l for k in ("공급구분", "계층", "신청자격", "공급대상", "공급유형", "유형")):
            roles["group"] = j
        elif roles["count"] is None and any(k in l for k in ("호수", "세대수")):
            roles["count"] = j
    return roles


def _col0_segments(page, table, carry: dict, key: str, y_start: float) -> list[tuple[float, float, str]]:
    """Text of merged first-column cells for rows below y_start (header excluded).

    1) real cell objects in column 0 → exact spans
    2) horizontal rules touching column 0 → spans between rules
    3) neither → cluster the column's words into labels and split at midpoints between label centres
    """
    xs = sorted({round(c[0], 1) for c in table.cells})
    if len(xs) < 2:
        return []
    c0x0, c0x1 = xs[0], xs[1]
    y_end = table.bbox[3]
    words = [w for w in page.extract_words() if c0x0 - 1 <= w["x0"] and w["x1"] <= c0x1 + 1 and w["top"] >= y_start - 1]
    cells0 = [c for c in table.cells if abs(c[0] - c0x0) < 2 and c[1] >= y_start - 1]
    bounds: list[tuple[float, float]] = []
    if cells0:
        bounds = sorted({(round(c[1], 1), round(c[3], 1)) for c in cells0})
    else:
        edges = [e for e in page.horizontal_edges
                 if e["x0"] < c0x1 - 2 and e["x1"] > c0x0 + 2 and y_start + 2 <= e["top"] <= y_end - 2]
        if edges:
            ys = sorted({round(y_start, 1), round(y_end, 1), *[round(e["top"], 1) for e in edges]})
            bounds = list(zip(ys, ys[1:]))
        elif words:
            clusters: list[list[dict]] = []
            for w in sorted(words, key=lambda w: w["top"]):
                if clusters and w["top"] - clusters[-1][-1]["bottom"] < 18:
                    clusters[-1].append(w)
                else:
                    clusters.append([w])
            centres = [((cl[0]["top"] + cl[-1]["bottom"]) / 2, " ".join(x["text"] for x in cl)) for cl in clusters]
            cuts = [y_start] + [(a[0] + b[0]) / 2 for a, b in zip(centres, centres[1:])] + [y_end]
            carry[key + "_approx"] = True
            return [(cuts[k], cuts[k + 1], centres[k][1]) for k in range(len(centres))]
    carry[key + "_approx"] = False
    segs = []
    for a, b in bounds:
        if b - a < 8:
            continue
        txt = " ".join(w["text"] for w in words if a - 1 <= w["top"] and w["bottom"] <= b + 1)
        txt = re.sub(r"^(총\s*계|소\s*계|합\s*계)\s*", "", txt).strip()
        if txt and not NUM_RE.match(txt.replace(" ", "")):
            carry[key] = txt
        elif carry.get(key):
            txt = carry[key]
        if txt:
            segs.append((a, b, txt))
    return segs


def _area_from(cells: list[str], roles: dict) -> tuple[float | None, str | None]:
    dec = None
    typ = None
    for j in roles["area_dec"] + roles["area"]:
        if j >= len(cells):
            continue
        c = cells[j]
        m = AREA_DEC.search(c)
        if m and 14 <= float(m.group(1)) <= 130:
            dec = dec or float(m.group(1))
            t = re.search(r"\(([0-9]{2,3}[A-Z]?[형]?)\)", c)
            typ = typ or (t.group(1) if t else None)
            continue
        m = AREA_TYPE.match(c)
        if m and 14 <= int(m.group(1)) <= 130:
            typ = typ or c.split("(")[0].strip()
    if dec is None and typ:
        dec = float(re.match(r"\d+", typ).group(0))       # 주택형 숫자(≈전용) — 근사
    return dec, typ


def units_from_rows(rows: list[list[str]], *, page=None, table=None, page_text: str = "",
                    carry: dict | None = None, all_rows: bool = False) -> list[Unit]:
    carry = carry if carry is not None else {}
    raw_rows = rows
    rows = [[_clean(c) for c in r] for r in rows]
    def _is_data(r):
        n_money = sum(bool(MONEY_RE.match(c.replace(" ", ""))) for c in r)
        if n_money >= 2:
            return True
        return n_money >= 1 and any(AREA_DEC.search(c) or NEWLYWED_RE.search(c) for c in r)
    h_end = next((i for i, r in enumerate(rows) if _is_data(r)), None)
    if not h_end:
        return []
    labels = _labels(rows[:h_end])
    roles = _col_roles(labels)
    page_scale = _scale_hint(page_text)
    has_monthly = any(_money_kind(l) == "monthly" for l in labels)
    supply_kind = None
    segs_dist, segs_cplx = [], []
    row_cells_geo = []
    if page is not None and table is not None:
        try:
            above = page.crop((0, max(0, table.bbox[1] - 70), page.width, table.bbox[1])).extract_text() or ""
            k = re.findall(r"(특별\s*공급|일반\s*공급|우선\s*공급)", above)
            supply_kind = re.sub(r"\s", "", k[-1]) if k else None
        except Exception:
            pass
        try:
            row_cells_geo = [r.cells for r in table.rows]
        except Exception:
            row_cells_geo = []
        try:
            first = (labels[0] if labels else "").replace(" ", "")
            y_start = min(c[1] for c in row_cells_geo[h_end] if c is not None) if row_cells_geo else table.bbox[1]
            if "자치구" in first:
                segs_dist = _col0_segments(page, table, carry, "dist", y_start)
            elif "단지" in first or any(k in first for k in ("주소", "소재지")):
                segs_cplx = _col0_segments(page, table, carry, "cplx", y_start)
        except Exception:
            pass

    def seg_text(segs, i):
        if not segs or i >= len(row_cells_geo):
            return None
        ys = [c[1] for c in row_cells_geo[i] if c is not None]
        if not ys:
            return None
        y = min(ys)
        return next((t for (a, b, t) in segs if a - 1 <= y <= b + 1), None)

    units: list[Unit] = []
    cur: Unit | None = None
    ff = {"dist": None, "cplx": None, "group": None}
    for i in range(h_end, len(rows)):
        r = rows[i]
        joined = " ".join(r)
        if not joined.strip() or re.search(r"(소\s*계|합\s*계|총\s*계)", joined):
            cur = None
            continue
        cplx = r[roles["cplx"]] if roles["cplx"] is not None and roles["cplx"] < len(r) else ""
        if not cplx and roles.get("addr") is not None and roles["addr"] < len(r):
            cplx = r[roles["addr"]]
        if re.fullmatch(r"계|합\s*계|소\s*계|총\s*계|계\s.*", cplx or ""):
            cur = None
            continue
        cplx_from_cell = bool(cplx)
        dist = r[roles["dist"]] if roles["dist"] is not None and roles["dist"] < len(r) else ""
        if not dist:
            dist = seg_text(segs_dist, i) or ""
        if not cplx and segs_cplx:
            cplx = seg_text(segs_cplx, i) or ""
        grp = ""
        if roles["group"] is not None and roles["group"] < len(r):
            grp = r[roles["group"]]
        if not grp:
            grp = next((c for c in r if GROUP_RE.search(c) and len(c) <= 30), "")
        area, utype = _area_from(r, roles)
        new_cplx = bool(cplx) and cplx != ff["cplx"]
        if area is None and grp and units and not new_cplx and roles["area"] \
                and all(j < len(raw_rows[i]) and raw_rows[i][j] is None for j in roles["area"]):
            area, utype = units[-1].exclusive_area_m2, units[-1].unit_type   # 세로 병합된 주택형·면적 셀
        if new_cplx:
            ff["cplx"] = cplx
            ff["group"] = None
            m = SEOUL_GU_RE.search(cplx.replace(" ", ""))
            if m and not dist:
                dist = m.group(0)
        if dist:
            m = SEOUL_GU_RE.search(dist.replace(" ", ""))
            ff["dist"] = (m.group(1) + "구") if m else ff["dist"]
        if new_cplx:
            from .geo import districts_in_text
            by_name = districts_in_text(cplx)
            if len(by_name) == 1 and (ff["dist"] is None or (cplx_from_cell and by_name[0] != ff["dist"])):
                ff["dist"] = by_name[0]               # 단지명 속 동/구 이름(병합셀 위치 추정보다 신뢰)
        if grp:
            ff["group"] = grp
        if area is not None or grp or (new_cplx and cplx_from_cell):
            from .geo import districts_in_text
            d = ff["dist"]
            by_name = districts_in_text(ff["cplx"] or "")
            dist_from_cell = roles["dist"] is not None and roles["dist"] < len(r) and bool(r[roles["dist"]])
            if len(by_name) == 1:
                d = by_name[0]                                 # 단지명 속 동/구 이름이 가장 신뢰도 높음
            elif not dist_from_cell and (carry.get("dist_approx") or (area is not None and area % 1 == 0)):
                d = None                                       # 병합셀 위치 추정 + 검증 수단 없음 → 미상 처리
            cur = Unit(target_group=ff["group"], exclusive_area_m2=area, unit_type=utype,
                       supply_kind=supply_kind, district=d)
            name = ff["cplx"]
            if name:
                m = ADDR_RE.search(name)
                cur.address = m.group(1) if m else None
                nm = name[: m.start()] if m else name
                nm = re.sub(r"\s*\(.*$", "", nm)          # "단지명 (동대문구 이문동 …)" → "단지명"
                cur.complex_name = re.sub(r"[\s(]+$", "", nm).strip()[:60] or None
            if roles["count"] is not None and roles["count"] < len(r) and INT_RE.match(r[roles["count"]] or "") \
                    and int(r[roles["count"]]) < 1000:
                cur.count = int(r[roles["count"]])
            money_j = [j for j, lab in enumerate(labels) if _money_kind(lab)]
            if units and money_j and units[-1].options and units[-1].target_group == cur.target_group \
                    and all(j < len(raw_rows[i]) and raw_rows[i][j] is None for j in money_j):
                cur.options = [o.model_copy() for o in units[-1].options]   # 세로 병합 셀: 윗 행 조건 공유
                if units[-1].supply_kind and not cur.supply_kind:
                    cur.supply_kind = units[-1].supply_kind
            units.append(cur)
        elif cur is not None and area is None:
            pass                                   # continuation row → options only
        if cur is None:
            continue
        tier = next((c for c in r if re.fullmatch(r"[A-D]", c or "")), None)
        dep = dep_lab = None
        dep_j = None
        found = False
        for j, c in enumerate(r):
            v = _num(c)
            lab = labels[j] if j < len(labels) else ""
            kind = _money_kind(lab)
            if v is None and kind == "monthly" and dep is not None:
                d = _num_dec(c)                       # 만원 단위 소수(예: 58.2 → 58.2만원)
                scale = "천원" if "천원" in lab.replace(" ", "") else "만원"
                if d is not None and scale == "만원" and (page_scale in (None, "만원")):
                    cur.options.append(RentOption(deposit=dep, monthly=int(round(d * 10_000)), label=_opt_label(dep_lab, tier)))
                    found = True
                    dep = None
                continue
            if v is None:
                continue
            if kind == "deposit":
                dep, dep_lab, dep_j = _to_won(v, "deposit", lab, page_scale), lab, j
            elif kind == "monthly" and dep is not None:
                mon = _to_won(v, "monthly", lab, page_scale)
                if mon is not None:
                    cur.options.append(RentOption(deposit=dep, monthly=mon, label=_opt_label(dep_lab, tier)))
                    found = True
                dep = None
        if dep is not None:                           # trailing deposit without a monthly cell in the grid
            mon = None
            if has_monthly and page is not None and table is not None and i < len(row_cells_geo):
                try:                                   # monthly column without borders
                    cells = row_cells_geo[i]
                    right = max(c[2] for c in cells if c is not None)
                    dc = cells[dep_j] if dep_j is not None and dep_j < len(cells) and cells[dep_j] else None
                    y0, y1 = (dc[1], dc[3]) if dc else (min(c[1] for c in cells if c), max(c[3] for c in cells if c))
                    ws = [w for w in page.extract_words() if w["x0"] >= right - 1 and w["top"] >= y0 - 1 and w["bottom"] <= y1 + 1]
                    nums = [x for x in (_num(w["text"]) for w in ws) if x is not None]
                    if nums:
                        mon = _to_won(nums[-1], "monthly", "(원)" if nums[-1] >= 10_000 else "", page_scale)
                except Exception:
                    mon = None
            if mon is None and not has_monthly:
                mon = 0                                # 전세형 표
            if mon is not None:
                cur.options.append(RentOption(deposit=dep, monthly=mon, label=_opt_label(dep_lab, tier) or ("전세" if mon == 0 else None)))

    out = []
    for u in units:
        g = u.target_group or ""
        if not all_rows and not NEWLYWED_RE.search(g):
            continue
        if all_rows and g and not NEWLYWED_RE.search(g) and GROUP_RE.search(g) and "일반" not in g:
            continue                                   # mixed table inside a newlywed notice: drop 청년/고령 rows
        if len(g) > 30:
            continue
        if u.exclusive_area_m2 is None and not u.options:
            continue
        if u.complex_name and (len(u.complex_name) > 40 or re.search(r"공급\s*유형|신청\s*자격|구\s*분|주택형", u.complex_name)):
            u.complex_name = None
        out.append(u)
    return out


def location_hint(text: str) -> tuple[str | None, str | None]:
    """(address, station hint) from 개요 lines like '주택위치 : 서울특별시 용산구 효창원로 80 (6호선 효창공원앞역 3번 출구)'."""
    m = re.search(r"(?:주택\s*위치|공급\s*위치|소\s*재\s*지|단지\s*위치|위\s*치)\s*[:：]\s*([^\n]{6,120})", text or "")
    if not m:
        return None, None
    line = m.group(1).strip()
    st = re.search(r"([가-힣0-9]+역)\s*(\d+번\s*출구)?", line)
    addr = re.split(r"\s*\(", line)[0].strip()
    return addr or None, (st.group(0) if st else None)


# ----------------------------------------------------------------------------- file types
def _pdf(path: str, all_rows: bool, max_pages: int) -> tuple[list[Unit], str]:
    units: list[Unit] = []
    texts: list[str] = []
    carry: dict = {}
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages[:max_pages]:
            t = page.extract_text() or ""
            texts.append(t)
            if not all_rows and not NEWLYWED_RE.search(t):
                continue
            try:
                tables = page.find_tables()
            except Exception:
                continue
            for tb in tables:
                try:
                    units.extend(units_from_rows(tb.extract(), page=page, table=tb, page_text=t,
                                                 carry=carry, all_rows=all_rows))
                except Exception:
                    continue
    return units, "\n".join(texts)


def _xlsx(path: str, all_rows: bool) -> tuple[list[Unit], str]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    units, texts = [], []
    for ws in wb.worksheets:
        rows = [[("" if v is None else (f"{v:,}" if isinstance(v, int) and v >= 1000 else str(v))) for v in r]
                for r in ws.iter_rows(values_only=True)]
        texts.append("\n".join(" ".join(r) for r in rows))
        units.extend(units_from_rows(rows, page_text=texts[-1], all_rows=all_rows))
    return units, "\n".join(texts)


def hwp_text(path: str) -> str:
    """HWP 5.0 본문 텍스트(문단 단위). 표 구조는 보존되지 않음."""
    import olefile
    f = olefile.OleFileIO(path)
    compressed = bool(f.openstream("FileHeader").read()[36] & 1)
    secs = sorted([e for e in f.listdir() if e[0] == "BodyText"], key=lambda e: int(e[1].replace("Section", "")))
    out = []
    for e in secs:
        data = f.openstream(e).read()
        if compressed:
            data = zlib.decompress(data, -15)
        i = 0
        while i + 4 <= len(data):
            h = struct.unpack("<I", data[i:i + 4])[0]
            i += 4
            tag, size = h & 0x3FF, (h >> 20) & 0xFFF
            if size == 0xFFF:
                size = struct.unpack("<I", data[i:i + 4])[0]
                i += 4
            rec = data[i:i + size]
            i += size
            if tag == 67:                                  # HWPTAG_PARA_TEXT
                t = "".join(ch for ch in rec.decode("utf-16le", errors="ignore") if ch >= " " or ch == "\t")
                if t.strip():
                    out.append(t.strip())
    return "\n".join(out)


def sniff(path: str) -> str:
    head = Path(path).read_bytes()[:8]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "hwp"                                       # OLE (HWP 5.0; 구형 xls도 OLE)
    if head.startswith(b"PK"):
        return "zip"                                       # xlsx / hwpx / zip
    return "unknown"


def extract_units(path: str, all_rows: bool = False, max_pages: int = 120, title: str = "") -> tuple[list[Unit], str]:
    """Return (units, full text) for PDF / XLSX / HWP(text only)."""
    kind = sniff(path)
    if kind == "pdf":
        units, text = _pdf(path, all_rows, max_pages)
        if not units and "(+)" in text:
            units = units_from_lh_text(text, title)        # LH 텍스트형 표
    elif kind == "zip":
        try:
            units, text = _xlsx(path, all_rows)
        except Exception:
            units, text = [], ""
    elif kind == "hwp":
        try:
            units, text = [], hwp_text(path)
        except Exception:
            units, text = [], ""
    else:
        units, text = [], ""
    addr, st = location_hint(text)
    for u in units:
        if not u.address and addr:
            u.address = addr
        if not u.station_hint and st:
            u.station_hint = st
    return _dedupe(units), text


def _merge_same_complex(units: list[Unit]) -> list[Unit]:
    """Same 단지·면적 found in several tables (임대조건표 + 전환표) → one unit, options merged."""
    out: list[Unit] = []
    index: dict[tuple, Unit] = {}
    for u in units:
        if not u.complex_name or u.exclusive_area_m2 is None:
            out.append(u)
            continue
        key = (re.sub(r"\s", "", u.complex_name), int(u.exclusive_area_m2),
               re.sub(r"\s", "", u.target_group or ""), u.supply_kind, (u.unit_type or "").upper())
        m = index.get(key)
        if m is None:
            index[key] = u
            out.append(u)
            continue
        if (m.exclusive_area_m2 or 0) % 1 == 0 and (u.exclusive_area_m2 or 0) % 1 != 0:
            m.exclusive_area_m2 = u.exclusive_area_m2      # keep the decimal (주거전용) value
            m.district = u.district or m.district          # 주거전용 소수 면적 표 = 본 임대조건표 → 그 자치구 우선
        else:
            m.district = m.district or u.district
        m.count = max(m.count or 0, u.count or 0) or None
        m.unit_type = m.unit_type or u.unit_type
        m.address = m.address or u.address
        m.options += [o for o in u.options if (o.deposit, o.monthly) not in {(x.deposit, x.monthly) for x in m.options}]
    return out


def _dedupe(units: Iterable[Unit]) -> list[Unit]:
    units = _merge_same_complex(list(units))
    for u in units:
        seen_o, uniq = set(), []
        for o in u.options:
            k = (o.deposit, o.monthly, o.label)
            if k not in seen_o:
                seen_o.add(k)
                uniq.append(o)
        u.options = uniq
    priced = [(u.complex_name, u.exclusive_area_m2) for u in units if u.options and u.exclusive_area_m2]
    units = [u for u in units if u.options or not any(
        abs((u.exclusive_area_m2 or -9) - a) < 0.05 and (c is None or c == u.complex_name) for c, a in priced)]
    seen, out = set(), []
    for u in units:
        key = (u.complex_name, u.unit_type, u.exclusive_area_m2, u.target_group, u.supply_kind,
               tuple((o.deposit, o.monthly) for o in u.options))
        if key in seen:
            continue
        seen.add(key)
        out.append(u)
    return out


# ----------------------------------------------------------------------------- 보증금↔월세 전환 규칙
_R2D = re.compile(r"월\s*임대료\s*(?:\(▼\))?\s*(?:→|를|에서)[^\n]{0,25}?(?:임대)?보증금|보증금으로\s*전환|임대보증금\s*↑|임대보증금\s*증액|증액\s*전환")


def conversion_rule(text: str) -> dict | None:
    """월세→보증금 전환(월세 인하) 규칙: {max_ratio, rate} from 공고문 text.

    Rate candidates < 4 % are 보증금→월세(감액) rates and are ignored.
    """
    best = None
    for m in _R2D.finditer(text or ""):
        win = text[max(0, m.start() - 60): m.end() + 220]
        r = re.search(r"(\d{2})\s*%\s*(?:까지|범위|를|이내)|최대\s*(\d{2})\s*%", win)
        rates = [float(x) for x in re.findall(r"(\d{1,2}(?:\.\d{1,2})?)\s*%", win)]
        rates = [x for x in rates if 4.0 <= x <= 10.0]
        ratio = int(r.group(1) or r.group(2)) if r else None
        if ratio and 10 <= ratio <= 90 and rates:
            best = {"max_ratio": ratio / 100, "rate": rates[0] / 100, "source": "공고문"}
            break
        if rates and best is None:
            best = {"max_ratio": None, "rate": rates[0] / 100, "source": "공고문(한도 미기재)"}
    return best


# ----------------------------------------------------------------------------- LH 텍스트형 임대조건표
_PLUS = re.compile(r"^\(\+\)\s*([\d,]+)\s+([\d,]+)\s+([\d,]+)")
_MONEY = re.compile(r"\d{1,3}(?:,\d{3})+")
_AREA2 = re.compile(r"(?<![\d.])(\d{2,3}\.\d{2})(?!\d)")
_TYPE = re.compile(r"^(\d{2}[A-Z]?)\b")
_OTHER_GROUP = re.compile(r"청년|대학생|주거급여|고령|수급")


def units_from_lh_text(text: str, title: str = "") -> list[Unit]:
    """LH 행복주택 등 테두리 없는 임대조건표(텍스트) 파서.

    Row pattern (verified on LH 2026-11-19 공고):
      (+)ΔD D' R'            ← 최대 전환(보증금 증액) 시 보증금(천원)·월임대료(원)
      신혼부부·
      <형> <호수> … <전용> … <보증금 계> <계약금> <잔금> <월임대료>
      한부모가족
      (-)…                   ← 최대 전환(감액) — ignored
    보증금 계 = 계약금 + 잔금 (천원) is used to locate the money columns.
    """
    names = [x.strip() for x in re.split(r"[,ㆍ]", re.sub(r"\s*(행복주택|국민임대|통합공공|예비입주자|입주자|모집).*$", "", title)) if x.strip()]
    keys = {(nm[-3:] if nm[-1].isdigit() else nm[-2:]): nm for nm in names}
    units: list[Unit] = []
    cur_cplx, plus, grp = None, None, None
    last_type, last_area = None, None
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        for k, nm in keys.items():
            if re.search(rf"(^|\s){re.escape(k)}(\s|/|$)", line):
                if cur_cplx != nm:
                    for u in units:
                        if u.complex_name is None:
                            u.complex_name = nm             # 단지명이 첫 행보다 뒤에 찍히는 레이아웃
                    cur_cplx = nm
        m = _PLUS.match(line)
        if m:
            plus = tuple(int(x.replace(",", "")) for x in m.groups())
            continue
        if line.startswith("(-)"):
            continue
        if "신혼" in line:
            grp = "신혼부부·한부모가족"
        elif _OTHER_GROUP.search(line) and not _MONEY.search(line):
            grp = None
        tm = _TYPE.match(line)
        am = _AREA2.search(line)
        if tm:
            last_type = tm.group(1)
        if am and 14 <= float(am.group(1)) <= 130:
            last_area = float(am.group(1))
        nums = [int(x.replace(",", "")) for x in _MONEY.findall(line)]
        dep = mon = None
        for i in range(len(nums) - 3):
            if abs(nums[i] - nums[i + 1] - nums[i + 2]) <= 2 and nums[i] >= 10_000 and nums[i + 3] >= 10_000:
                dep, mon = nums[i] * 1_000, nums[i + 3]
                break
        if dep is None:
            continue
        if grp:
            u = Unit(complex_name=cur_cplx, unit_type=last_type, exclusive_area_m2=last_area,
                     target_group=grp, options=[RentOption(deposit=dep, monthly=mon)])
            if plus and plus[1] * 1_000 > dep and plus[2] < mon:
                u.options.append(RentOption(deposit=plus[1] * 1_000, monthly=plus[2], converted=True,
                                            base_deposit=dep, base_monthly=mon,
                                            label=f"공고 최대전환 +{plus[0] / 10:,.0f}만"))
            units.append(u)
        grp, plus = None, None
    from .geo import districts_in_text
    for u in units:
        ds = districts_in_text(u.complex_name or "")
        u.district = ds[0] if len(ds) == 1 else None
    return units
