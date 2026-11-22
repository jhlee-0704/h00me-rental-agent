"""LH 청약플러스(apply.lh.or.kr) 공고 상세·첨부 — API 키 없이 HTML로 수집.

Verified 2026-11-22 on a live notice page:
  - 첨부: <a href="javascript:fileDownLoad('69490179');">…공고문(…).pdf</a>
  - 다운로드: GET /lhapply/lhFile.do?fileid=<id>   (page JS: location.href = "/lhapply/lhFile.do?fileid="+fileId)
Some runners get a 263-byte placeholder page instead (access-blocked); then SourceUnavailable is raised.
"""
from __future__ import annotations

import html as _html
import re
from pathlib import Path

from ..http import Http, SourceUnavailable
from ..models import Attachment, Notice

BASE = "https://apply.lh.or.kr"
_LINK = re.compile(r"""fileDownLoad\(\s*['"](\d+)['"]\s*\)\s*;?\s*["']\s*>\s*([^<]{2,200}?)\s*<""")
_WANT = re.compile(r"\.(pdf|xlsx|xls)$", re.I)


def parse_attachments(page: str) -> list[tuple[str, str]]:
    """[(fileid, filename)] in page order, de-duplicated."""
    out, seen = [], set()
    for fid, name in _LINK.findall(page):
        name = _html.unescape(name).strip()
        if fid not in seen:
            seen.add(fid)
            out.append((fid, name))
    return out


def fetch_detail(http: Http, n: Notice, workdir: Path, max_files: int = 4) -> list[str]:
    r = http.get(n.url)
    if len(r.content) < 2000 or "임시페이지" in r.content[:3000].decode("utf-8", errors="ignore"):
        raise SourceUnavailable(f"{n.url}: LH placeholder page (blocked)")
    files = parse_attachments(r.text)
    diag = [f"files={len(files)}"]
    workdir.mkdir(parents=True, exist_ok=True)
    # 공고문 PDF 우선, 그다음 주택목록·엑셀; 팸플릿·서류 zip은 제외
    ranked = sorted([f for f in files if _WANT.search(f[1]) and not re.search(r"팸플릿|팜플렛|조감도|평면도|서류|안내문", f[1])],
                    key=lambda f: (0 if "공고" in f[1] else 1 if any(k in f[1] for k in ("주택", "목록", "내역")) else 2))
    got = 0
    for i, (fid, name) in enumerate(ranked[:max_files]):
        dest = workdir / f"att{i}{Path(name).suffix.lower()}"
        if not (dest.exists() and dest.stat().st_size > 2048):
            resp = http.get(BASE + "/lhapply/lhFile.do", params={"fileid": fid})
            if len(resp.content) <= 2048 or "text/html" in resp.headers.get("Content-Type", ""):
                diag.append(f"{name}: 다운로드 실패")
                continue
            dest.write_bytes(resp.content)
        n.attachments.append(Attachment(name=name, url=f"{BASE}/lhapply/lhFile.do?fileid={fid}", local_path=str(dest)))
        got += 1
    n.detail_fetched = True
    diag.append(f"downloaded={got}")
    return diag
