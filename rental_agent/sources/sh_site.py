"""SH(i-sh.co.kr) 공고 상세·첨부 — 국내 IP 전용.

Detail page markers (cross-checked with public open-source SH clients, 2026-11):
  - 첨부 행: <th>첨부(파일)</th><td> … <a class="btnAttach" onclick="existFile('N')"> …
  - 미리보기: /app/com/util/htmlConverter.do?…file_seq=N
  - 메타: inline JS `downList = [{oriFileNm, fileSeq, fileTp, …}]`
Download strategy (first that works):
  1) the site's own endpoints: existFile.do check → innoFD.do stream (works from overseas too, honest UA)
  2) Playwright (optional): click each attachment and capture the download
  3) htmlConverter preview HTML → saved as .html (text-only fallback)
No header spoofing. Note: SH answers plain `curl` with an error redirect; this client's UA is accepted.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

from ..http import Http, SourceUnavailable
from ..models import Attachment, Notice

BASE = "https://www.i-sh.co.kr"


def _down_list(html: str) -> list[dict]:
    m = re.search(r"downList[\"']?\s*[:=]\s*(\[[\s\S]*?\])\s*[;,}]", html)
    if not m:
        return []
    try:
        v = json.loads(m.group(1))
        return v if isinstance(v, list) else []
    except Exception:
        return []


def _exist_file_templates(html: str) -> list[str]:
    """URL candidates used by the page's existFile()/download JS."""
    out = []
    m = re.search(r"function\s+existFile\s*\([^)]*\)\s*\{([\s\S]{0,1500}?)\n\s*\}", html)
    body = m.group(1) if m else ""
    for src in (body, html):
        for u in re.findall(r"[\"'](/[A-Za-z0-9_/\-.]+(?:[Ff]ile|[Dd]own)[A-Za-z0-9_/\-.]*\.do)[^\"']*[\"']", src):
            if u not in out:
                out.append(u)
        if out:
            break
    return out


def parse_detail(html: str, page_url: str) -> tuple[list[dict], list[str], list[str]]:
    """Return (file metas, preview urls, download url templates)."""
    if "error/error.html" in html[:2000] or "<title>오류" in html[:2000]:
        raise SourceUnavailable(f"{page_url}: SH error page")
    metas = _down_list(html)
    previews = [urllib.parse.urljoin(BASE, u) for u in re.findall(r"href=[\"']([^\"']*htmlConverter\.do[^\"']*)", html)]
    seqs = re.findall(r"existFile\(\s*['\"]?(\d+)['\"]?\s*\)", html)
    if not metas and seqs:
        metas = [{"fileSeq": s} for s in dict.fromkeys(seqs)]
    return metas, previews, _exist_file_templates(html)


def _looks_like_file(resp) -> bool:
    ct = resp.headers.get("Content-Type", "")
    return len(resp.content) > 2048 and "text/html" not in ct


def _url_base(page_url: str) -> str:
    path = urllib.parse.urlsplit(page_url).path
    return BASE + ("/app" if path.startswith("/app") else "/main")


def fetch_detail(http: Http, n: Notice, workdir: Path, use_browser: bool = True) -> list[str]:
    """Download attachments of an SH notice into workdir. Returns diagnostics.

    Primary path = the page's own download flow (innorix.config.js, verified 2026-11-07):
      POST {base}/com/file/existFile.do {brdId, seq, fileSeq, fileTp} → resultCode "1"
      GET  {base}/com/file/innoFD.do?brdId=…&seq=…&fileTp=…&fileSeq=…   → file stream
    """
    diag: list[str] = []
    r = http.get(n.url)
    if "error" in r.url:
        raise SourceUnavailable(f"{n.url}: redirected to {r.url}")
    html = r.text
    metas, previews, _ = parse_detail(html, n.url)
    previews = [p.replace("&amp;", "&") for p in previews]
    base = _url_base(r.url)
    diag.append(f"files={len(metas)}")
    workdir.mkdir(parents=True, exist_ok=True)
    got = 0
    for i, m in enumerate(metas):
        name = m.get("oriFileNm") or f"file{m.get('fileSeq')}"
        dest = workdir / f"att{i}{(Path(name).suffix or '.bin').lower()}"
        if not (dest.exists() and dest.stat().st_size > 2048):
            params = {"brdId": m.get("brdId", ""), "seq": m.get("seq", ""), "fileTp": m.get("fileTp", ""),
                      "fileSeq": m.get("fileSeq", "")}
            try:
                chk = http.post(base + "/com/file/existFile.do", data=params)
                if '"resultCode":"0"' in chk.text:
                    diag.append(f"{name}: 파일 없음")
                    continue
                resp = http.get(base + "/com/file/innoFD.do", params=params)
                if _looks_like_file(resp):
                    dest.write_bytes(resp.content)
            except SourceUnavailable as e:
                diag.append(f"{name}: {e}")
        if dest.exists() and dest.stat().st_size > 2048:
            n.attachments.append(Attachment(name=name, url=n.url, local_path=str(dest)))
            got += 1
    if got < len(metas) and use_browser:
        try:
            got += _browser_download(n, workdir, diag)
        except Exception as e:  # playwright missing or blocked
            diag.append(f"browser: {type(e).__name__}")
    if got == 0:
        for i, pv in enumerate(previews[:4]):          # text-only fallback
            try:
                resp = http.get(pv)
                dest = workdir / f"preview{i}.html"
                dest.write_text(resp.text, encoding="utf-8")
                n.attachments.append(Attachment(name=f"preview{i}", url=pv, local_path=str(dest), kind="preview-html"))
            except SourceUnavailable:
                continue
    n.detail_fetched = True
    diag.append(f"downloaded={got}")
    return diag


def _browser_download(n: Notice, workdir: Path, diag: list[str]) -> int:
    from playwright.sync_api import sync_playwright   # optional: pip install playwright && playwright install chromium
    count = 0
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.on("dialog", lambda d: d.accept())
        pg.goto(n.url, wait_until="domcontentloaded", timeout=45_000)
        links = pg.locator("a.btnAttach")
        k = links.count()
        diag.append(f"browser attach links={k}")
        for i in range(k):
            try:
                with pg.expect_download(timeout=45_000) as dl:
                    links.nth(i).click()
                d = dl.value
                ext = Path(d.suggested_filename).suffix.lower() or ".bin"
                dest = workdir / f"att{i}{ext}"
                d.save_as(str(dest))
                n.attachments.append(Attachment(name=d.suggested_filename, url=n.url, local_path=str(dest)))
                count += 1
            except Exception as e:
                diag.append(f"browser link {i}: {type(e).__name__}")
        b.close()
    return count
