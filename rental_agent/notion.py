"""Notion 발행: 날마다 부모 페이지 아래에 하위 페이지 '공공임대 브리핑 YYYY-MM-DD'를 만든다.

Env (.env):
  NOTION_TOKEN            내부 통합(Internal integration) 시크릿 (ntn_… / secret_…)
  NOTION_PARENT_PAGE_ID   리포트를 모을 부모 페이지 ID(페이지 URL 끝 32자리) 또는 페이지 URL
같은 날 다시 실행하면 그날 페이지를 휴지통으로 보내고 새로 만든다(data/state.json에 페이지 ID 기록).

리포트 마크다운(report.render 출력) → Notion 블록:
  # / ## / ###(####)  → heading_1/2/3        > 줄들   → quote
  | 표 |              → table(첫 줄 머리글)   - 항목   → bulleted_list_item
  [L1]: url          → 링크 정의(본문 [제목][L1]을 링크로 바꿈)
  **굵게**, [제목](<url>), <br>(표 셀 줄바꿈)
API 한도: 블록 배열 100개, rich_text 조각 2,000자, 요청당 블록 1,000개 → 나눠서 추가. 429 → Retry-After 후 재시도.
"""
from __future__ import annotations

import re
import time

import requests

from . import env

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
_ID_RE = re.compile(r"([0-9a-fA-F]{32})|([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_DEF_RE = re.compile(r"^\[(L\d+)\]:\s*(\S+)\s*$")
_INLINE = re.compile(
    r"\*\*(?P<b>.+?)\*\*"
    r"|\[(?P<rt>(?:[^\[\]]|\[[^\]]*\])+)\]\[(?P<ref>L\d+)\]"
    r"|\[(?P<lt>(?:[^\[\]]|\[[^\]]*\])+)\]\(<?(?P<url>https?://[^)>\s]+)>?\)"
    r"|(?P<br><br>)")


def page_id(s: str | None) -> str | None:
    """페이지 URL이나 ID → 32자리 ID.

    URL이면 경로(물음표 앞) 마지막 ID를 쓴다. 단 '?p=<ID>'(다른 페이지 안에서 연 페이지)는 그 ID.
    '?v=<ID>'(데이터베이스 보기 ID)나 '?pvs=', '?source=' 같은 꼬리는 무시.
    """
    if not s:
        return None
    s = s.strip().strip('"').strip("'")
    path, _, query = s.partition("?")
    m = re.search(r"(?:^|&)p=([0-9a-fA-F-]{32,36})", query)
    target = m.group(1) if m else path
    found = None
    for found in _ID_RE.finditer(target):
        pass
    return (found.group(1) or found.group(2)).replace("-", "").lower() if found else None


# ----------------------------------------------------------------------------- markdown → blocks
def _rt(text: str, bold: bool = False, url: str | None = None) -> list[dict]:
    out = []
    for i in range(0, len(text), 1900):          # rich_text 조각당 2,000자 제한
        t = {"type": "text", "text": {"content": text[i:i + 1900]}}
        if url:
            t["text"]["link"] = {"url": url}
        if bold:
            t["annotations"] = {"bold": True}
        out.append(t)
    return out


def inline(s: str, refs: dict[str, str]) -> list[dict]:
    out: list[dict] = []
    pos = 0
    for m in _INLINE.finditer(s):
        if m.start() > pos:
            out += _rt(s[pos:m.start()])
        if m.group("b") is not None:
            for t in inline(m.group("b"), refs):
                t.setdefault("annotations", {})["bold"] = True
                out.append(t)
        elif m.group("ref"):
            out += _rt(m.group("rt"), url=refs.get(m.group("ref")))
        elif m.group("url"):
            out += _rt(m.group("lt"), url=m.group("url"))
        else:
            out += _rt("\n")
        pos = m.end()
    if pos < len(s):
        out += _rt(s[pos:])
    return out[:100] or _rt("")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def md_to_blocks(md: str) -> list[dict]:
    lines = md.splitlines()
    refs = {m.group(1): m.group(2) for m in (_DEF_RE.match(x) for x in lines) if m}
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip() or _DEF_RE.match(ln):
            i += 1
            continue
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = _cells(lines[i])
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            width = max(len(r) for r in rows)
            blocks.append({"type": "table", "table": {
                "table_width": width, "has_column_header": True, "has_row_header": False,
                "children": [{"type": "table_row", "table_row": {
                    "cells": [inline(c, refs) if c else [] for c in r + [""] * (width - len(r))]}} for r in rows[:100]]}})
            continue
        if ln.startswith(">"):
            q = []
            while i < len(lines) and lines[i].startswith(">"):
                q.append(lines[i][1:].strip())
                i += 1
            blocks.append({"type": "quote", "quote": {"rich_text": inline("\n".join(x for x in q if x), refs)}})
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", ln)
        if m:
            h = f"heading_{min(len(m.group(1)), 3)}"
            blocks.append({"type": h, h: {"rich_text": inline(m.group(2), refs)}})
        elif re.match(r"^\s*[-*]\s+", ln):
            blocks.append({"type": "bulleted_list_item",
                           "bulleted_list_item": {"rich_text": inline(re.sub(r"^\s*[-*]\s+", "", ln), refs)}})
        else:
            blocks.append({"type": "paragraph", "paragraph": {"rich_text": inline(ln, refs)}})
        i += 1
    return blocks


def chunks(blocks: list[dict], max_blocks: int = 100, max_total: int = 800) -> list[list[dict]]:
    """요청 하나에 블록 100개, 하위(표 행) 포함 총량 제한."""
    out, cur, tot = [], [], 0
    for b in blocks:
        w = 1 + len((b.get("table") or {}).get("children", []))
        if cur and (len(cur) >= max_blocks or tot + w > max_total):
            out.append(cur)
            cur, tot = [], 0
        cur.append(b)
        tot += w
    if cur:
        out.append(cur)
    return out


# ----------------------------------------------------------------------------- API
class Notion:
    def __init__(self, timeout: float = 30.0):
        self.token = env.get("NOTION_TOKEN")
        self.parent = page_id(env.get("NOTION_PARENT_PAGE_ID"))
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {self.token}", "Notion-Version": VERSION,
                               "Content-Type": "application/json"})

    def configured(self) -> bool:
        return bool(self.token and self.parent)

    def _call(self, method: str, path: str, **kw) -> dict:
        for attempt in range(5):
            r = self.s.request(method, API + path, timeout=self.timeout, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(float(r.headers.get("Retry-After", 2 ** attempt)))
                continue
            if r.status_code >= 400:
                try:
                    msg = r.json().get("message", r.text[:200])
                except ValueError:
                    msg = r.text[:200]
                raise RuntimeError(f"Notion {r.status_code}: {msg}")
            return r.json()
        raise RuntimeError(f"Notion {r.status_code}: 재시도 초과")

    def whoami(self) -> str:
        me = self._call("GET", "/users/me")             # 401이면 토큰 문제
        try:
            pg = self._call("GET", f"/pages/{self.parent}")
        except RuntimeError as e:
            if "404" in str(e):
                raise RuntimeError(
                    f"토큰은 정상(통합 '{me.get('name')}'), 그러나 페이지 ID {self.parent}를 볼 수 없음(404). "
                    "① 그 페이지 ··· → 연결에 이 통합을 추가했는지 ② 링크가 데이터베이스가 아닌 일반 페이지인지 "
                    "③ 통합을 만든 워크스페이스와 페이지의 워크스페이스가 같은지 확인") from None
            raise
        pg_title = None
        pg_title = "".join(t.get("plain_text", "") for p in pg.get("properties", {}).values()
                           if p.get("type") == "title" for t in p.get("title", []))
        return f"통합 '{me.get('name')}' → 부모 페이지 '{pg_title or self.parent}'"

    def publish(self, title: str, md: str, old_page: str | None = None) -> tuple[str, str]:
        """부모 페이지 아래에 새 페이지 생성 → (page_id, url). old_page가 있으면 휴지통으로."""
        if old_page:
            try:
                self._call("PATCH", f"/pages/{old_page}", json={"archived": True})
            except RuntimeError:
                pass
        parts = chunks(md_to_blocks(md))
        pg = self._call("POST", "/pages", json={
            "parent": {"page_id": self.parent},
            "icon": {"type": "emoji", "emoji": "🏠"},
            "properties": {"title": {"title": _rt(title)}},
            "children": parts[0] if parts else []})
        for part in parts[1:]:
            self._call("PATCH", f"/blocks/{pg['id']}/children", json={"children": part})
        return pg["id"], pg.get("url", "")
