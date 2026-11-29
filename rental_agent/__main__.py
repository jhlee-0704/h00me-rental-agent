"""CLI
  python -m rental_agent run [--notify] [--no-details]   수집·판정·리포트(+디스코드)
  python -m rental_agent doctor                           환경·소스·키·디스코드 점검
  python -m rental_agent notify-test                      디스코드 테스트 메시지
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import yaml

from . import env
from .models import Preferences, Profile, load_profile
from .pipeline import ROOT, run


def _load_yaml(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}   # 메모장 BOM 허용


def _configs(a):
    prof_path = Path(a.profile)
    if not prof_path.exists():
        prof_path = ROOT / "config" / "profile.example.yaml"
        print(f"[warn] {a.profile} 없음 → {prof_path.name} 사용 (자격은 '미확인')", file=sys.stderr)
    profile, prefs = load_profile(_load_yaml(prof_path)), Preferences(**_load_yaml(Path(a.prefs)))
    prefs.budget.resolve(profile)
    return profile, prefs, _load_yaml(Path(a.rules))


def cmd_run(a) -> int:
    try:
        return _run(a)
    except Exception as e:                       # 실패도 알림: 조용히 멈추면 공고를 놓친다
        import traceback
        traceback.print_exc()
        if a.notify:
            try:
                from .notify import Discord
                d = Discord()
                if d.configured():
                    d.send({"content": f"public-rental-agent 실행 실패: {type(e).__name__}: {str(e)[:300]}\n"
                                       "PC에서 `python -m rental_agent doctor`로 점검하세요.", "embeds": [], "file": None})
            except Exception:
                pass
        return 1


def _run(a) -> int:
    from .report import render
    profile, prefs, rules = _configs(a)
    today = date.fromisoformat(a.today) if a.today else date.today()
    res = run(profile, prefs, rules, today=today, fetch_details=not a.no_details)
    md = render(res, profile, prefs, rules)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / f"{today}.md").write_text(md, encoding="utf-8")
    (out / "latest.md").write_text(md, encoding="utf-8")
    dump = {"today": str(today), "mode": res["mode"], "sources": res["sources"],
            "items": [{"notice": res["notices"][u].model_dump(mode="json"), "eval": e.model_dump(mode="json"),
                       "new": u in res["new"]} for u, e in res["evals"].items()]}
    (ROOT / "data" / "latest.json").write_text(json.dumps(dump, ensure_ascii=False, indent=1), encoding="utf-8")
    print(md if a.print else f"report: {out / 'latest.md'}")
    if a.notify:
        notion_url, notion_err = _publish_notion(md, today)
        from .notify import Discord, build_payloads
        policy = (env.get("NOTIFY_POLICY") or "always").lower()
        relevant_new = [u for u in res["new"] | res["changed"] if u in res["evals"] and not res["evals"][u].excluded_reason]
        soon = [n for n in res["open"] if n.deadline and 0 <= (n.deadline - today).days <= 3]
        if policy == "changes" and not relevant_new and not soon and not res["first_run"]:
            print("discord: 변동 없음 → 전송 생략 (NOTIFY_POLICY=changes)")
            return 0
        d = Discord()
        if not d.configured():
            print("[error] 디스코드 설정 없음(.env: DISCORD_BOT_TOKEN+DISCORD_CHANNEL_ID|USER_ID 또는 DISCORD_WEBHOOK_URL)", file=sys.stderr)
            return 2
        n = d.send_all(build_payloads(res, profile, prefs, rules, md, notion_url=notion_url, notion_err=notion_err))
        print(f"discord: {n} message(s) sent")
    return 0


def _publish_notion(md: str, today) -> tuple[str | None, str | None]:
    """노션 설정이 있으면 그날 페이지 발행 → (url, 오류). 실패해도 디스코드 전송은 계속."""
    from .notion import Notion
    from .pipeline import load_state, save_state
    nt = Notion()
    if not nt.configured():
        return None, None
    try:
        st = load_state()
        pages = st.setdefault("notion_pages", {})
        pid, url = nt.publish(f"공공임대 브리핑 {today}", md, old_page=pages.get(str(today)))
        pages[str(today)] = pid
        save_state(st)
        print(f"notion: {url}")
        return url, None
    except Exception as e:
        print(f"[warn] 노션 발행 실패: {e}", file=sys.stderr)
        return None, f"{type(e).__name__}: {str(e)[:150]}"


def cmd_notify_test(a) -> int:
    from .notify import Discord
    d = Discord()
    if not d.configured():
        print("디스코드 설정 없음 (.env 확인)")
        return 2
    print(d.whoami())
    d.send({"content": "public-rental-agent 연결 테스트: 이 메시지가 보이면 설정 완료입니다.", "embeds": [], "file": None})
    print("sent")
    return 0


def cmd_doctor(a) -> int:
    from .http import Http
    from .pipeline import detect_mode, lh_key
    ok = True

    def line(name, good, msg):
        nonlocal ok
        ok = ok and (good is not False)
        tag = {True: "OK  ", False: "FAIL", None: "--  "}[good]
        print(f"[{tag}] {name}: {msg}")

    import importlib.util
    for mod, need in (("pdfplumber", True), ("openpyxl", True), ("olefile", True), ("yaml", True), ("playwright", False)):
        has = importlib.util.find_spec(mod) is not None
        line(f"python 패키지 {mod}", has if need else (True if has else None),
             "설치됨" if has else ("필수 — pip install -r requirements.txt" if need else "선택(SH 첨부 다운로드 보조)"))
    h = Http(timeout=20, retries=1)
    try:
        ip = h.s.get("https://ipinfo.io/json", timeout=10).json()
        line("출구 IP", ip.get("country") == "KR" or None, f"{ip.get('country')} {ip.get('city')}")
    except Exception as e:
        line("출구 IP", None, f"확인 불가 ({type(e).__name__})")
    mode = detect_mode(h)
    line("실행 모드", True if mode == "kr" else None, mode + (" — LH 원문 접근 가능" if mode == "kr" else " — LH 원문 차단(LH는 목록 미러만, SH·청년안심은 원문 수집)"))
    for name, url in (("서울주거포털", "https://housing.seoul.go.kr/site/main/sh/publicLease/list"),
                      ("청년안심주택", "https://soco.seoul.go.kr/youth/main/main.do"),
                      ("SH 원문", "https://www.i-sh.co.kr/app/lay2/program/S1T294C297/www/brd/m_247/list.do?multi_itm_seq=2"),
                      ("LH 청약플러스", "https://apply.lh.or.kr/lhapply/main.do")):
        try:
            r = h.s.get(url, timeout=20)
            body = r.content[:4000].decode("utf-8", errors="ignore")
            good = r.status_code == 200 and "error" not in r.url and "임시페이지" not in body and len(r.content) > 2000
            line(name, good, f"HTTP {r.status_code} {len(r.content)}B" + ("" if good else " (차단/오류 페이지)"))
        except Exception as e:
            line(name, False, f"{type(e).__name__}")
    key = lh_key()
    if key:
        try:
            from .sources import lh_api
            js = h.s.get(lh_api.LIST, params={"serviceKey": key, "PG_SZ": 1, "PAGE": 1, "UPP_AIS_TP_CD": "06"}, timeout=20)
            good = js.status_code == 200 and "dsList" in js.text
            line("LH API 키", good, f"HTTP {js.status_code}" + ("" if good else f" 응답: {js.text[:120]}"))
        except Exception as e:
            line("LH API 키", False, f"{type(e).__name__}")
    else:
        line("LH API 키", None, "미설정 — LH 공고는 서울주거포털 목록만(상세·공급정보 없음)")
    kk = env.get("KAKAO_REST_API_KEY")
    if kk:
        try:
            r = h.s.get("https://dapi.kakao.com/v2/local/search/address.json", params={"query": "서울특별시 중구 세종대로 110"},
                        headers={"Authorization": f"KakaoAK {kk}"}, timeout=15)
            line("Kakao 키", r.status_code == 200, f"HTTP {r.status_code}")
        except Exception as e:
            line("Kakao 키", False, f"{type(e).__name__}")
    else:
        line("Kakao 키", None, "미설정 — 역 도보시간은 청년안심주택(역 350m 규정)만 산출")
    from .notify import Discord
    d = Discord()
    if d.configured():
        try:
            line("디스코드", True, d.whoami())
        except Exception as e:
            line("디스코드", False, str(e)[:200])
    else:
        line("디스코드", False, "미설정 — .env에 DISCORD_* 입력")
    from .notion import Notion
    nt = Notion()
    if nt.configured():
        try:
            line("노션", True, nt.whoami())
        except Exception as e:
            line("노션", False, str(e)[:200] + " — 부모 페이지에 통합을 연결했는지 확인(페이지 ··· → 연결)")
    elif env.get("NOTION_TOKEN") or env.get("NOTION_PARENT_PAGE_ID"):
        line("노션", False, "NOTION_TOKEN과 NOTION_PARENT_PAGE_ID 둘 다 필요")
    else:
        line("노션", None, "미설정 — 리포트는 디스코드 첨부·reports 폴더로만")
    prof = ROOT / "config" / "profile.yaml"
    line("프로필", prof.exists() or None, str(prof) if prof.exists() else "config/profile.yaml 없음(예시 사용)")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    env.load_env()
    ap = argparse.ArgumentParser(prog="rental_agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="collect + evaluate + write report")
    r.add_argument("--profile", default=str(ROOT / "config" / "profile.yaml"))
    r.add_argument("--prefs", default=str(ROOT / "config" / "preferences.yaml"))
    r.add_argument("--rules", default=str(ROOT / "config" / "rules.yaml"))
    r.add_argument("--no-details", action="store_true")
    r.add_argument("--notify", action="store_true", help="send the report to Discord")
    r.add_argument("--print", action="store_true", help="print the full report")
    r.add_argument("--today", default=None, help="YYYY-MM-DD (testing)")
    sub.add_parser("doctor", help="check environment, sources, keys, Discord")
    sub.add_parser("notify-test", help="send a Discord test message")
    a = ap.parse_args(argv)
    return {"run": cmd_run, "doctor": cmd_doctor, "notify-test": cmd_notify_test}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
