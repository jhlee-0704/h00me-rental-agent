"""Markdown daily report (Korean)."""
from __future__ import annotations

from collections import Counter

from .eligibility import household_size, income_base, income_ratio, income_total, is_dual
from .models import Evaluation, Notice, Profile, RentOption, Unit
from .scoring import option_cost_score

PROGRAM_KO = {
    "mirinae_apt": "장기전세Ⅱ(아파트형 미리내집)", "mirinae_house": "일반주택형 미리내집(매입Ⅱ)",
    "long_jeonse": "장기전세Ⅰ", "happy": "행복주택", "happy_nhtown": "신혼희망타운 행복주택",
    "national": "국민임대", "integrated": "통합공공임대", "buy_nw1": "신혼·신생아 매입임대Ⅰ",
    "buy_nw2": "신혼·신생아 매입임대Ⅱ", "jeonse_nw1": "신혼·신생아 전세임대Ⅰ", "jeonse_nw2": "신혼·신생아 전세임대Ⅱ",
    "ddeun": "든든전세", "custom_nw": "신혼부부 수요자맞춤형", "long_safe_nw": "장기안심(미리내집 연계)",
    "youth_safe_public": "청년안심주택(공공임대)", "youth_safe_private": "청년안심주택(민간임대)",
    "general_buy": "일반/장기미임대 매입임대", "unknown": "미분류",
}
MARK = {"PASS": "적합", "WARN": "경계", "UNKNOWN": "미확인", "FAIL": "부적합"}


def won(v: int | float | None) -> str:
    if v is None:
        return "?"
    v = float(v)
    if v >= 1e8:
        return f"{v / 1e8:.2f}억"
    return f"{v / 1e4:,.0f}만"


def opt(o: RentOption | None) -> str:
    if o is None:
        return "-"
    lab = f" [{o.label}]" if o.label else ""
    return f"{won(o.deposit)} / 월 {won(o.monthly)}{lab}"


def _best_opt(u: Unit | None, prefs) -> RentOption | None:
    if not u or not u.options:
        return None
    return max(u.options, key=lambda o: option_cost_score(o, prefs))


def _row(n: Notice, e: Evaluation, prefs) -> str:
    u = e.best_unit
    d = (u.district if u and u.district else None) or n.district or ("서울 전역" if n.citywide else "?")
    walk = f"{u.nearest_station or ''} {u.walk_min_est:.0f}분" if u and u.walk_min_est is not None else "-"
    area = f"{u.exclusive_area_m2:g}㎡" if u and u.exclusive_area_m2 else "-"
    dl = str(n.deadline) if n.deadline else (n.status or "-")
    return (f"| {e.fit_score:.0f} | {PROGRAM_KO.get(n.program, n.program)} | [{n.title[:38]}]({n.url}) | {d} | "
            f"{walk} | {area} | {opt(_best_opt(u, prefs))} | {MARK[e.eligibility]} | {dl} |")


def _detail(n: Notice, e: Evaluation, prefs) -> list[str]:
    L = [f"#### {n.title}", f"- 링크: {n.url}", f"- 사업: {PROGRAM_KO.get(n.program, n.program)} · 운영 {n.operator}"
         f" · 게시 {n.posted} · 마감/신청 {n.deadline or '-'} · 상태 {n.status or '-'}"]
    L.append(f"- 자격 판정: **{MARK[e.eligibility]}** — " + "; ".join(f"{c.item} {MARK[c.status]}({c.detail})" for c in e.checks))
    if n.units:
        ok = [u for u in n.units
              if (u.district or n.district) not in prefs.excluded_districts
              and (u.exclusive_area_m2 or 0) >= prefs.min_area_m2 - 3]
        L.append(f"- 신혼부부 공급 세대(추출): {len(n.units)}개 타입, 지역·면적(≥{prefs.min_area_m2 - 3:g}㎡) 충족 {len(ok)}개")
        for u in sorted(ok, key=lambda x: -(x.exclusive_area_m2 or 0))[:8]:
            L.append(f"  - {u.complex_name or ''} {u.address or ''} | {u.supply_kind or ''} {u.target_group} {u.unit_type or ''} "
                     f"전용 {u.exclusive_area_m2}㎡ ×{u.count or '?'} | "
                     + " · ".join(opt(o) for o in u.options[:4]))
    if e.flags:
        L.append("- 비고: " + " / ".join(e.flags))
    if n.notes:
        L.append("- 메모: " + " / ".join(n.notes))
    return L


CADENCE_PROGRAMS = ["mirinae_apt", "long_jeonse", "happy", "happy_nhtown", "national", "buy_nw1", "buy_nw2",
                    "mirinae_house", "youth_safe_public", "integrated", "ddeun"]


def cadence(state: dict, today) -> list[str]:
    from datetime import date as _d
    from statistics import median
    by: dict[tuple[str, str], list] = {}
    for rec in (state.get("notices") or {}).values():
        if rec.get("program") in CADENCE_PROGRAMS and rec.get("posted") and "정정" not in rec.get("title", ""):
            op = "LH" if (rec.get("operator") or "").startswith("LH") else "SH/서울"
            by.setdefault((rec["program"], op), []).append(_d.fromisoformat(rec["posted"]))
    rows = []
    for (prog, op), ds in sorted(by.items()):
        ds = sorted(set(ds))
        gaps = [(b - a).days for a, b in zip(ds, ds[1:]) if (b - a).days > 20]
        nxt = "-"
        if gaps:
            g = median(gaps)
            from datetime import timedelta
            eta = ds[-1] + timedelta(days=int(g))
            nxt = f"{eta} 전후 (중앙 간격 {g:.0f}일, n={len(ds)})" + (" — 예상일 경과" if eta < today else "")
        rows.append(f"| {PROGRAM_KO.get(prog, prog)} | {op} | {ds[-1]} | {nxt} |")
    if not rows:
        return ["이력 부족."]
    return ["| 사업 | 운영 | 최근 게시 | 다음 예상 |", "|---|---|---|---|"] + rows


def render(res: dict, profile: Profile, prefs, rules: dict) -> str:
    today = res["today"]
    notices, evals = res["notices"], res["evals"]
    L = [f"# 공공임대 일일 리포트 — {today}", ""]
    L.append(f"- 실행 모드: {'국내 IP — SH·LH·청년안심 원문 수집' if res.get('mode') == 'kr' else '해외 IP — SH·청년안심 원문, LH는 목록만'}")
    L.append("- 소스: " + " · ".join(f"{k} {v}" for k, v in res["sources"].items()))
    L.append(f"- 수집 {len(notices)}건 · 신규 {len(res['new'])}건{' (최초 실행: 전부 신규 처리)' if res['first_run'] else ''}"
             f" · 변경 {len(res['changed'])}건 · 신혼부부 관련 진행중 {len(res['open'])}건")
    tot, ratio = income_total(profile), income_ratio(profile, rules)
    if tot is not None:
        n = household_size(profile)
        L.append(f"- 가구 {n}인 · 월소득 {won(tot)} = 도시근로자 월평균소득({won(income_base(rules, n))})의 **{ratio:.0f}%**"
                 f"{' · 맞벌이' if is_dual(profile) else ''}")
    else:
        L.append("- 프로필 소득 미입력 → 자격은 '미확인'으로 표시 (config/profile.yaml 작성 필요)")
    L.append("")

    items = sorted(((notices[u], e) for u, e in evals.items()), key=lambda t: -t[1].fit_score)
    rec = [(n, e) for n, e in items if not e.excluded_reason and not (n.citywide and not n.units) and e.fit_score >= 55]
    city = [(n, e) for n, e in items if not e.excluded_reason and n.citywide and not n.units]
    other = [(n, e) for n, e in items if not e.excluded_reason and (n, e) not in rec and (n, e) not in city]
    excl = [(n, e) for n, e in items if e.excluded_reason]

    head = "| 점수 | 사업 | 공고 | 자치구 | 역·도보(추정) | 전용 | 보증금/월세(예산 대비 최적) | 자격 | 마감/상태 |\n|---|---|---|---|---|---|---|---|---|"
    L += ["## 1. 추천 (진행중 · 조건 부합도순)", ""]
    if rec:
        L += [head] + [_row(n, e, prefs) for n, e in rec] + [""]
        for n, e in rec:
            L += _detail(n, e, prefs) + [""]
    else:
        L += ["오늘 기준 추천 임계(55점) 이상 공고 없음.", ""]

    L += ["## 2. 세대 목록 미확보 공고 — 원문 확인 필요", "",
          ("해외 IP 실행: LH 원문·API가 차단되어 LH 공고는 세대 정보를 읽지 못함. 자격·사업 유형만 판정."
           if res.get("mode") != "kr" else
           "국내 IP 실행이지만 첨부에서 세대 표를 추출하지 못한 공고(첨부 형식 미지원·다운로드 실패). 비고의 진단 메시지 참고."), ""]
    if city:
        L += [head] + [_row(n, e, prefs) for n, e in city] + [""]
        for n, e in city:
            L += _detail(n, e, prefs) + [""]
    else:
        L += ["해당 없음.", ""]

    L += ["## 3. 참고 (조건 일부 벗어남 · 유동 범위)", ""]
    if other:
        L += [head] + [_row(n, e, prefs) for n, e in other] + [""]
    else:
        L += ["해당 없음.", ""]

    L += ["## 4. 다음 공고 예상 (게시 이력 기반, 참고용)", ""]
    L += cadence(res.get("state") or {}, today)
    L += [""]

    L += ["## 5. 제외 요약", ""]
    c = Counter(e.excluded_reason.split(":")[0] for _, e in excl)
    L += [f"- {k}: {v}건" for k, v in c.most_common()] or ["- 없음"]
    for n, e in excl[:15]:
        L.append(f"  - {n.title[:50]} → {e.excluded_reason}")
    L += ["", "## 6. 한계", "",
          "- 역 도보시간 = 직선거리 × 1.3 ÷ 75 m/분 (역 좌표: Wikidata 중심점). 청년안심주택은 역 350 m 이내 규정으로 처리.",
          "- PDF 표 자동추출 결과는 오차 가능 → 신청 전 공고문 원문 확인.",
          "- 자격 기준값은 config/rules.yaml (출처·기준일 명시). 공고별 예외 조항은 반영 못 할 수 있음."]
    return "\n".join(L)
