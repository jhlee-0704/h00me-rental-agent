"""Markdown daily report (Korean)."""
from __future__ import annotations

from collections import Counter

from .eligibility import household_size, income_base, income_ratio, income_total, is_dual, person_inputs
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


def role_label(e: Evaluation, profile: Profile | None = None) -> str:
    """신청 명의 짧은 표시: 나 / 배우자 / 무관."""
    me = (profile.applicant.name if profile else None) or "나"
    sp = (profile.spouse.name if profile else None) or "배우자"
    return {"me": me, "spouse": sp, "either": "무관"}.get(e.applicant_role or "", "-")


def role_reason(e: Evaluation) -> str:
    """role_note에서 근거 부분('결론 — 근거')."""
    note = e.role_note or ""
    return note.split(" — ", 1)[1] if " — " in note else note


def role_text(e: Evaluation) -> str:
    """'**결론** — 근거' (예: **배우자 명의로만 자격 충족** — 연령: …)."""
    head, _, why = (e.role_note or "").partition(" — ")
    return f"**{head}**" + (f" — {why}" if why else "")


def role_summary(items: list, profile: Profile) -> list[str]:
    """사업(맞춤형은 자치구까지)별 신청 명의 요약 표."""
    by: dict[tuple[str, str, str], list] = {}
    for n, e in items:
        if e.excluded_reason or not e.applicant_role:
            continue
        prog = PROGRAM_KO.get(n.program, n.program) + (f"({n.district})" if n.program == "custom_nw" and n.district else "")
        by.setdefault((prog, role_label(e, profile), role_reason(e)), []).append(n)
    if not by:
        return ["판정 대상 공고 없음."]
    order = {"나": 0, "배우자": 0, "무관": 2}
    rows = sorted(by.items(), key=lambda kv: (order.get(kv[0][1], 1), kv[0][0]))
    out = ["| 사업 | 신청 명의 | 근거 | 공고 |", "|---|---|---|---|"]
    for (prog, lab, why), ns in rows:
        out.append(f"| {prog} | **{lab}** | {why or '-'} | {len(ns)}건 |")
    return out


def won(v: int | float | None) -> str:
    if v is None:
        return "?"
    v = float(v)
    if v >= 1e8:
        return f"{v / 1e8:.2f}억"
    return f"{v / 1e4:,.0f}만"


def opt(o: RentOption | None, prefs=None) -> str:
    if o is None:
        return "-"
    lab = f" [{o.label}]" if o.label else ""
    s = f"{won(o.deposit)} / 월 {won(o.monthly)}{lab}"
    if prefs is not None and prefs.budget.equity is not None:
        s += " → " + burden_text(o, prefs)
    return s


def burden_text(o: RentOption, prefs, short: bool = False) -> str:
    """월 부담금액 = 월세 + 대출 납입금 (관리비 별도)."""
    from .scoring import finance
    f = finance(o, prefs)
    if f.cost is None:
        return f"자금부족(필요대출 {won(f.loan)})"
    if not f.loan:
        return f"월 부담 {won(f.burden)}(월세만, 대출 없음)"
    yrs = prefs.budget.repayment_years
    if short:
        return f"월 부담 {won(f.burden)}(이자만) / {won(f.burden_amortized)}({yrs}년 원리금)"
    return (f"월 부담 {won(f.burden)} = 월세 {won(f.rent)} + 이자 {won(f.interest)} (만기일시) / "
            f"{won(f.burden_amortized)} = 월세 {won(f.rent)} + 원리금 {won(f.payment)} ({yrs}년 균등) · "
            f"{f.product} 대출 {won(f.loan)}")


def _best_opt(u: Unit | None, prefs) -> RentOption | None:
    if not u or not u.options:
        return None
    from .scoring import s_cost
    return s_cost(u, prefs)[1]


def _opt_short(o: RentOption, prefs) -> str:
    tag = " [전환]" if o.converted else (f" [{o.label}]" if o.label else "")
    s = f"{won(o.deposit)}/월 {won(o.monthly)}{tag}"
    if prefs.budget.equity is not None:
        from .scoring import finance
        f = finance(o, prefs)
        s += f" → 부담 {won(f.burden)}" if f.cost is not None else " → 자금부족"
    return s


BADGE = {"PASS": "✅ 적합", "WARN": "⚠️ 경계", "UNKNOWN": "❔ 미확인", "FAIL": "❌ 부적합"}
ICON = {"PASS": "✅", "WARN": "⚠️", "UNKNOWN": "❔", "FAIL": "❌"}
WEEK = "월화수목금토일"


class Links:
    """본문은 [제목][L1], 주소는 문서 끝에 모아 둔다 → 원문(.md) 그대로 읽어도 표가 깨지지 않음."""
    def __init__(self):
        self.urls: list[str] = []

    def ref(self, url: str | None) -> str | None:
        if not url:
            return None
        if url not in self.urls:
            self.urls.append(url)
        return f"L{self.urls.index(url) + 1}"

    def md(self, text: str, url: str | None) -> str:
        r = self.ref(url)
        return f"[{text}][{r}]" if r else text

    def footer(self) -> list[str]:
        return [f"[L{i + 1}]: {u}" for i, u in enumerate(self.urls)]


def short_title(t: str, n: int = 40) -> str:
    import re
    t = re.sub(r"^\s*\[(민간임대|공공임대)\]\s*", "", t or "")
    return t if len(t) <= n else t[: n - 1] + "…"


def _md(d) -> str:
    return f"{d.month}/{d.day}({WEEK[d.weekday()]})"


def dday(n: Notice, today) -> str:
    if not n.deadline:
        return n.status or "-"
    left = (n.deadline - today).days
    tag = "마감" if left < 0 else ("**오늘 마감**" if left == 0 else (f"**D-{left}**" if left <= 3 else f"D-{left}"))
    return f"{_md(n.deadline)} {tag}"


def _where(n: Notice, u: Unit | None) -> str:
    d = (u.district if u and u.district else None) or n.district or ("서울 전역" if n.citywide else "?")
    if u and u.walk_min_est is not None:
        return f"{d} · {u.nearest_station or '역'} {u.walk_min_est:.0f}분"
    return d


def _money(o: RentOption | None) -> str:
    return "-" if o is None else f"{won(o.deposit)} / {won(o.monthly)}"


def _burden_short(o: RentOption | None, prefs) -> str:
    if o is None or prefs.budget.equity is None:
        return "-"
    from .scoring import finance
    f = finance(o, prefs)
    if f.cost is None:
        return "자금 부족"
    return f"**{won(f.burden)}**"


def _burden_lines(o: RentOption, prefs) -> list[str]:
    from .scoring import finance
    f = finance(o, prefs)
    if f.cost is None:
        return [f"❌ 자금 부족 — 필요 대출 {won(f.loan)}이 한도를 넘음"]
    if not f.loan:
        return [f"**{won(f.burden)}** = 월세 {won(f.rent)} (대출 없음)"]
    yrs = prefs.budget.repayment_years
    return [f"**{won(f.burden)}** = 월세 {won(f.rent)} + 이자 {won(f.interest)} (만기일시, 원금은 퇴거 때 보증금으로 상환)",
            f"{won(f.burden_amortized)} = 월세 {won(f.rent)} + 원리금 {won(f.payment)} ({yrs}년 균등 상환 시)",
            f"{f.product} 대출 {won(f.loan)}"]


def _summary_row(n: Notice, e: Evaluation, prefs, profile, links: Links, today) -> str:
    u = e.best_unit
    o = _best_opt(u, prefs)
    area = f"{u.exclusive_area_m2:g}㎡" if u and u.exclusive_area_m2 else "-"
    return (f"| {e.fit_score:.0f} | {links.md(short_title(n.title, 34), n.url)} | {PROGRAM_KO.get(n.program, n.program)} | "
            f"{_where(n, u)} | {area} | {_money(o)} | {_burden_short(o, prefs)} | {ICON[e.eligibility]} | "
            f"{role_label(e, profile)} | {dday(n, today)} |")


SUMMARY_HEAD = ["| 점수 | 공고 | 사업 | 위치·역 도보 | 전용 | 보증금 / 월세 | 월 부담 | 자격 | 신청 | 마감 |",
                "|--:|---|---|---|--:|---|--:|:-:|:-:|---|"]


def _card(idx: int, n: Notice, e: Evaluation, prefs, profile, links: Links, today) -> list[str]:
    u = e.best_unit
    o = _best_opt(u, prefs)
    L = [f"### {idx}. {short_title(n.title, 60)}",
         f"**{e.fit_score:.0f}점** · {BADGE[e.eligibility]} · {PROGRAM_KO.get(n.program, n.program)} · {_where(n, u)}"
         f" · 마감 {dday(n, today)} · {links.md('공고 원문', n.url)}", ""]
    rows = []
    if o is not None:
        tag = f" ({o.label})" if o.label and not o.converted else ""
        rows.append(("💰 추천 조건", f"{won(o.deposit)} / 월 {won(o.monthly)}{tag}"
                     + (f"<br>월세→보증금 전환 적용 · 원래 {won(o.base_deposit)} / 월 {won(o.base_monthly)}" if o.converted else "")))
        if prefs.budget.equity is not None:
            rows.append(("💸 월 부담", "<br>".join(_burden_lines(o, prefs)) + f"<br>관리비 별도(약 {won(prefs.budget.mgmt_fee)})"))
    if u and (u.address or u.complex_name):
        rows.append(("📍 단지", " · ".join(dict.fromkeys(x for x in (u.complex_name, u.address) if x))))
    if e.role_note:
        rows.append(("👤 신청 명의", role_text(e)))
    todo = [f"{c.item}: {c.detail.split(' — ')[0]}" for c in e.checks if c.status in ("FAIL", "WARN", "UNKNOWN")]
    todo += [x for x in e.flags if not x.startswith("마감 D-")]
    if todo:
        rows.append(("⚠️ 확인할 점", "<br>".join(todo)))
    if rows:
        L += ["| 항목 | 내용 |", "|---|---|"] + [f"| {k} | {v.replace('|', '/')} |" for k, v in rows] + [""]
    if n.units:
        ok = [x for x in n.units if (x.district or n.district) not in prefs.excluded_districts
              and (x.exclusive_area_m2 or 0) >= prefs.min_area_m2 - 3]
        show = sorted(ok or n.units, key=lambda x: -(x.exclusive_area_m2 or 0))[:8]
        L.append(f"**세대별 조건** — 신혼부부 {len(n.units)}개 타입 중 "
                 + (f"지역·면적(≥{prefs.min_area_m2 - 3:g}㎡) 충족 {len(ok)}개" if ok else f"면적 기준 충족 없음, 전체 표시"))
        L += ["", "| 단지·타입 | 전용 | 세대 | 보증금 / 월세 | 월 부담 |", "|---|--:|--:|---|--:|"]
        for x in show:
            name = " ".join(filter(None, [x.complex_name, x.unit_type, x.supply_kind])) or (x.target_group or "-")
            for k, op in enumerate(x.options[:4] or [None]):
                tag = " (전환)" if op and op.converted else (f" ({op.label})" if op and op.label else "")
                first = k == 0
                L.append(f"| {name if first else ''} | {f'{x.exclusive_area_m2:g}㎡' if first and x.exclusive_area_m2 else ''} | "
                         f"{(x.count or '?') if first else ''} | {_money(op)}{tag} | {_burden_short(op, prefs).strip('*')} |")
        L.append("")
    by = f" — {role_label(e, profile)} 명의 기준" if e.applicant_role in ("me", "spouse") else ""
    L.append(f"**자격 판정{by}**")
    L += [f"- {ICON[c.status]} {c.item}: {c.detail}" for c in e.checks]
    if n.notes:
        L.append(f"- 진단: {' / '.join(dict.fromkeys(n.notes))}")
    L.append("")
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
    links = Links()
    items = sorted(((notices[u], e) for u, e in evals.items()), key=lambda t: -t[1].fit_score)
    rec = [(n, e) for n, e in items if not e.excluded_reason and not (n.citywide and not n.units) and e.fit_score >= 55]
    city = [(n, e) for n, e in items if not e.excluded_reason and n.citywide and not n.units]
    other = [(n, e) for n, e in items if not e.excluded_reason and (n, e) not in rec and (n, e) not in city]
    excl = [(n, e) for n, e in items if e.excluded_reason]
    soon = [n for n, e in rec + city + other if n.deadline and 0 <= (n.deadline - today).days <= 3]
    me, sp = profile.applicant.name or "나", profile.spouse.name or "배우자"

    L = [f"# 🏠 공공임대 브리핑 — {today}({WEEK[today.weekday()]})", ""]
    L.append(f"> **추천 {len(rec)}건** · 마감 3일 이내 {len(soon)}건 · 신혼부부 관련 진행중 {len(res['open'])}건"
             f" (신규 {len(res['new'])} · 변경 {len(res['changed'])}{' · 최초 실행' if res['first_run'] else ''})  ")
    tot, ratio = income_total(profile), income_ratio(profile, rules)
    if tot is not None:
        n_ = household_size(profile)
        L.append(f"> 가구 {n_}인 · 소득 {won(tot)} = 기준 {won(income_base(rules, n_))}의 **{ratio:.0f}%**"
                 f"{' · 맞벌이' if is_dual(profile) else ''}"
                 + (f" · 자기자금 {won(prefs.budget.equity)}" if prefs.budget.equity is not None else ""))
    else:
        L.append("> ❔ 프로필 소득 미입력 → 자격은 '미확인' (config/profile.yaml 작성 필요)")
    miss = [w for w, h in ((me, "applicant"), (sp, "spouse")) if not person_inputs(profile, h)]
    if miss:
        L.append(f">  \n> ❔ {', '.join(miss)} 개인 항목(생년월일·서울 전입일·청약통장) 미입력 → 연령·가점·신청 명의 판정이 제한됨")
    L.append("")

    L += ["## 1. 추천 한눈에 보기", ""]
    if rec:
        L += SUMMARY_HEAD + [_summary_row(n, e, prefs, profile, links, today) for n, e in rec]
        L += ["", "월 부담 = 월세 + 대출이자(만기일시 기준, 관리비 별도). 보증금/월세는 공고 조건 중 월 부담이 가장 작은 것.", ""]
    else:
        L += ["오늘 추천 기준(55점) 이상 공고 없음.", ""]

    L += ["## 2. 누구 명의로 신청할까", "",
          f"{me}·{sp}를 각각 신청자로 놓고 자격 → 순위 → 가점 → 동점 처리 순으로 비교. "
          "연령·본인 명의 청약통장·거주기간은 신청자 본인 기준, 소득·자산·무주택은 세대 기준.", ""]
    L += role_summary(rec + city + other, profile) + [""]

    L += ["## 3. 추천 공고 상세", ""]
    if rec:
        for i, (n, e) in enumerate(rec, 1):
            L += _card(i, n, e, prefs, profile, links, today)
    else:
        L += ["해당 없음.", ""]

    L += ["## 4. 원문 확인 필요 (세대 표를 못 읽은 공고)", ""]
    if city:
        L += SUMMARY_HEAD + [_summary_row(n, e, prefs, profile, links, today) for n, e in city] + [""]
        for n, e in city:
            if n.notes:
                L.append(f"- {short_title(n.title)}: {' / '.join(dict.fromkeys(n.notes))}")
        L.append("")
    else:
        L += ["해당 없음.", ""]

    L += ["## 5. 참고 (점수 55점 미만 · 조건 일부 벗어남)", ""]
    if other:
        L += SUMMARY_HEAD + [_summary_row(n, e, prefs, profile, links, today) for n, e in other] + [""]
    else:
        L += ["해당 없음.", ""]

    L += ["## 6. 다음 공고 예상 (게시 이력 기반, 참고용)", ""]
    L += cadence(res.get("state") or {}, today) + [""]

    L += ["## 7. 제외된 공고", ""]
    if excl:
        L += ["| 사유 | 공고 |", "|---|---|"]
        for n, e in sorted(excl, key=lambda t: t[1].excluded_reason or ""):
            L.append(f"| {e.excluded_reason} | {links.md(short_title(n.title, 50), n.url)} |")
    else:
        L.append("없음.")
    L += ["", "## 8. 수집 상태 · 한계", ""]
    L.append(f"- 실행 모드: {'LH 원문 접근 가능 — SH·LH·청년안심 원문 수집' if res.get('mode') == 'kr' else 'LH 원문 차단 — SH·청년안심만 원문, LH는 목록만'}")
    L.append("- 소스: " + " · ".join(f"{k} {v}" for k, v in res["sources"].items()))
    L += ["- 역 도보시간 = 직선거리 × 1.3 ÷ 75 m/분 (역 좌표: Wikidata). 청년안심주택은 역 350 m 이내 규정으로 처리.",
          "- PDF 표 자동추출 결과는 오차 가능 → 신청 전 공고문 원문 확인.",
          "- 자격 기준값은 config/rules.yaml (출처·기준일 명시). 공고별 예외 조항은 반영 못 할 수 있음.",
          "- 신청 명의 비교는 공고 원문으로 확인한 개인 기준(연령·본인 통장·거주기간)만 반영. 세대주 요건·서류 명의는 공고별로 확인.",
          ""]
    L += links.footer()
    return "\n".join(L) + "\n"
