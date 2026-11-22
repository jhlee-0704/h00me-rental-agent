"""Rule engine: Profile × program rule (config/rules.yaml) → tri-state checks + rank/points.

Definitions (monthly KRW):
  B(n)      기준소득 100%: rules[program.base] (기본 = 전년도 도시근로자 월평균소득, 통합공공 = 기준 중위소득)
            n>8(중위) / n>5(도시근로자) → 마지막 값 + extra·(초과 인원)
  bonus     = small_household_bonus[n] + 10·birth_level (birth_bonus_income 사업만)
  limit_t   = B(n) × (pct_t + bonus) / 100,  pct_t = 맞벌이면 pct_dual_t (있을 때)
  birth_level = 0 | 1 (2023-03-28 이후 출생·태아 1명) | 2 (그런 자녀 2명+, 또는 1명 + 그 이전 출생 미성년 자녀)
Tier pass ⇔ income ≤ limit_t ∧ assets ≤ assets_max_t[birth_level] ∧ car ≤ car_max_t[birth_level]
Status: PASS | WARN (여유 < 5% 또는 후순위) | UNKNOWN (입력 누락·규칙 미검증) | FAIL. Overall = worst.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from typing import NamedTuple

from .geo import SEOUL_GU
from .models import CHECK_ORDER, CheckResult, Profile, swap_roles

BIRTH_CUTOFF = date(2023, 3, 28)


def _years(d0: date | None, d1: date) -> float | None:
    return None if d0 is None else (d1 - d0).days / 365.2425


def _fmt(won) -> str:
    if won is None:
        return "?"
    won = float(won)
    return f"{won / 1e8:.2f}억" if abs(won) >= 1e8 else f"{won / 1e4:,.0f}만"


# ----------------------------------------------------------------------------- household
def household_size(p: Profile, count_fetus: bool = True) -> int:
    return 2 + len(p.children_birth_dates) + (1 if p.pregnant and count_fetus else 0) + p.other_members


def minor_children(p: Profile, on: date) -> int:
    return sum(1 for d in p.children_birth_dates if _years(d, on) < 19) + (1 if p.pregnant else 0)


def birth_level(p: Profile, on: date) -> int:
    new = sum(1 for d in p.children_birth_dates if d >= BIRTH_CUTOFF) + (1 if p.pregnant else 0)
    old_minor = sum(1 for d in p.children_birth_dates if d < BIRTH_CUTOFF and _years(d, on) < 19)
    if new == 0:
        return 0
    return 2 if (new >= 2 or old_minor >= 1) else 1


def youngest_age(p: Profile, on: date) -> float | None:
    if p.pregnant:
        return 0.0
    ages = [_years(d, on) for d in p.children_birth_dates]
    return min(ages) if ages else None


def income_base(rules: dict, n: int, key: str = "income_base_monthly") -> int:
    t = rules[key]
    top = max(k for k in t if isinstance(k, int))
    if n <= top:
        return int(t[n])
    return int(t[top]) + int(t["per_extra_member"]) * (n - top)


def income_total(p: Profile) -> int | None:
    if p.gross_monthly_income is not None:
        return p.gross_monthly_income
    a, s = p.applicant.monthly_income, p.spouse.monthly_income
    if a is None or s is None:
        return None
    return a + s + (p.other_members_monthly_income or 0)


def is_dual(p: Profile) -> bool | None:
    if p.dual_earner is not None:
        return p.dual_earner
    a, s = p.applicant.monthly_income, p.spouse.monthly_income
    if a is None or s is None:
        return None
    return a > 0 and s > 0


def _asset_limits(rules: dict, spec, default_total=None, default_car=None):
    """'national' / 'sixyear' / 'jeonse_seoul' → rules.asset_sets_2026 값, 아니면 그대로."""
    if isinstance(spec, str):
        st = (rules.get("asset_sets_2026") or {}).get(spec) or {}
        return st.get("total"), st.get("car")
    return default_total, default_car


def _months_since_open(acc, on: date) -> float | None:
    if acc is None:
        return None
    if acc.opened is not None:
        return (on - acc.opened).days / 30.44
    return float(acc.payments) if acc.payments else None    # 가입일 미입력 → 납입회차 ≈ 최소 가입개월


def income_ratio(p: Profile, rules: dict, key: str = "income_base_monthly") -> float | None:
    tot = income_total(p)
    return None if tot is None else tot / income_base(rules, household_size(p), key) * 100


def _pick(v, lvl: int):
    """scalar or [base, birth1, birth2] list → value for birth level."""
    if isinstance(v, list):
        return v[min(lvl, len(v) - 1)]
    return v


# ----------------------------------------------------------------------------- checks
def check_target(p: Profile, prog: dict, on: date) -> CheckResult:
    if not prog.get("newlywed_track", True):
        return CheckResult(item="대상", status="FAIL", detail="신혼부부 공급 없음")
    ymax = prog.get("marriage_years_max", 7)
    yc = youngest_age(p, on)
    alt = prog.get("child_age_alt")                     # e.g. 6 → 혼인 중 6세 이하 자녀
    if p.marital_status == "engaged":
        if prog.get("allow_engaged", True):
            note = prog.get("engaged_note", "입주 전 혼인 증명")
            return CheckResult(item="대상", status="PASS", detail=f"예비신혼부부 신청 가능({note})")
        return CheckResult(item="대상", status="FAIL", detail="예비신혼부부 불가")
    y = _years(p.marriage_date, on)
    if y is None:
        return CheckResult(item="대상", status="UNKNOWN", detail="혼인신고일 미입력")
    if y <= ymax:
        return CheckResult(item="대상", status="PASS", detail=f"혼인 {y:.1f}년 ≤ {ymax}년")
    if alt and yc is not None and yc <= alt:
        st = prog.get("child_age_alt_status", "PASS")
        return CheckResult(item="대상", status=st, detail=f"혼인 {y:.1f}년 > {ymax}년이나 {alt}세 이하 자녀로 인정"
                           + (" (후순위)" if st == "WARN" else ""))
    if prog.get("married_any_status"):
        return CheckResult(item="대상", status=prog["married_any_status"], detail=f"혼인 {y:.1f}년: 일반 혼인가구(최후순위)")
    return CheckResult(item="대상", status="FAIL", detail=f"혼인 {y:.1f}년 > {ymax}년")


def check_homeless(p: Profile, prog: dict, on: date) -> list[CheckResult]:
    out = []
    if p.all_members_homeless is None:
        out.append(CheckResult(item="무주택", status="UNKNOWN", detail="무주택세대구성원 여부 미입력"))
    elif not p.all_members_homeless:
        out.append(CheckResult(item="무주택", status="FAIL", detail="세대원 중 주택(분양권 포함) 소유"))
    elif p.owns_presale_right:
        out.append(CheckResult(item="무주택", status="FAIL", detail="분양권·입주권 보유 = 주택 소유로 간주"))
    else:
        out.append(CheckResult(item="무주택", status="PASS", detail="세대 전원 무주택"))
    yrs = prog.get("no_ownership_years")                 # 미리내집: 부부 모두 공고일 전 5년 계속 무주택
    if yrs:
        if p.ever_owned_home is None:
            out.append(CheckResult(item=f"{yrs}년 무주택", status="UNKNOWN", detail="주택 소유 이력 미입력"))
        elif not p.ever_owned_home:
            out.append(CheckResult(item=f"{yrs}년 무주택", status="PASS", detail="소유 이력 없음"))
        else:
            y = _years(p.last_home_disposal_date, on)
            st = "UNKNOWN" if y is None else ("PASS" if y >= yrs else "FAIL")
            out.append(CheckResult(item=f"{yrs}년 무주택", status=st,
                                   detail=f"마지막 처분 후 {y:.1f}년" if y is not None else "처분일 미입력"))
    return out


def check_tiers(p: Profile, prog: dict, rules: dict, on: date) -> list[CheckResult]:
    tiers = prog.get("income") or []
    lvl = birth_level(p, on)
    key = prog.get("base", "income_base_monthly")
    n = household_size(p)
    tot, dual = income_total(p), is_dual(p)
    base = income_base(rules, n, key)
    bonus = (prog.get("small_household_bonus") or {}).get(n, 0) + (10 * lvl if prog.get("birth_bonus_income") else 0)
    assets_def, car_def = _asset_limits(rules, prog.get("assets"), prog.get("total_assets_max"), prog.get("car_max"))
    res: list[CheckResult] = []
    if not tiers:
        res.append(CheckResult(item="소득", status="PASS", detail="소득 기준 없음"))
    best = None
    lines = []
    for t in tiers:
        pct = (t.get("pct_dual") if (dual and t.get("pct_dual")) else t["pct"]) + bonus
        lim = base * pct / 100
        if isinstance(t.get("assets"), str):
            t_tot, t_car = _asset_limits(rules, t["assets"])
        else:
            t_tot, t_car = t.get("assets_max", assets_def), t.get("car_max", car_def)
        a_lim = _pick(t_tot, lvl)
        c_lim = _pick(t_car, lvl)
        inc_ok = None if tot is None else tot <= lim
        a_ok = None if (a_lim and p.total_assets is None) else (True if not a_lim else p.total_assets <= a_lim)
        c_ok = None if (c_lim and p.car_value is None) else (True if not c_lim else p.car_value <= c_lim)
        lines.append(f"{t.get('name', '')}: " + ("소득 무관" if pct >= 1000 else f"{pct}%={_fmt(lim)}")
                     + (f", 자산≤{_fmt(a_lim)}" if a_lim else "")
                     + (f", 차≤{_fmt(c_lim)}" if c_lim else ""))
        if inc_ok and a_ok is not False and c_ok is not False:
            if best is None:
                best = (t, lim, pct, a_lim, c_lim, a_ok, c_ok)
    head = (f"가구 {n}인{', 맞벌이' if dual else (', 맞벌이 여부 미입력→외벌이 기준' if dual is None and tot is not None else '')}"
            + (f", 출생가산 {lvl}단계" if lvl else "")
            + (f", 월 {_fmt(tot)}(기준의 {tot / base * 100:.0f}%)" if tot is not None else ", 소득 미입력"))
    if not tiers:
        return res
    if tot is None:
        return [CheckResult(item="소득·자산", status="UNKNOWN", detail=f"{head} | " + "; ".join(lines))]
    if best is None:
        why = "소득 초과" if all(tot > base * ((t.get('pct_dual') if dual and t.get('pct_dual') else t['pct']) + bonus) / 100 for t in tiers) \
            else "자산/자동차 초과"
        return [CheckResult(item="소득·자산", status="FAIL", detail=f"{head} → {why} | " + "; ".join(lines))]
    t, lim, pct, a_lim, c_lim, a_ok, c_ok = best
    margin = (lim - tot) / lim
    st = "WARN" if margin < 0.05 else "PASS"
    if a_ok is None or c_ok is None:
        st = "UNKNOWN"
    msg = f"{head} → 충족 최하위 구간 '{t.get('name', '')}' (한도 {_fmt(lim)}, 여유 {margin * 100:.0f}%)"
    if t.get("note"):
        msg += f" · {t['note']}"
    if a_ok is None or c_ok is None:
        msg += " · 자산/자동차 미입력"
    return [CheckResult(item="소득·자산", status=st, detail=msg)]


def check_soft_assets(p: Profile, prog: dict) -> CheckResult | None:
    soft = prog.get("total_assets_soft_max")
    if not soft:
        return None
    if p.total_assets is None:
        return CheckResult(item="총자산(특공)", status="UNKNOWN", detail=f"미입력 (특별공급 한도 {_fmt(soft)})")
    if p.total_assets > soft:
        return CheckResult(item="총자산(특공)", status="WARN", detail=f"{_fmt(p.total_assets)} > {_fmt(soft)}: {prog.get('soft_note', '')}")
    return CheckResult(item="총자산(특공)", status="PASS", detail=f"{_fmt(p.total_assets)} ≤ {_fmt(soft)}")


def _applicant_label(p: Profile) -> str:
    return f"신청자({p.applicant.name})" if p.applicant.name else "신청자 본인"


def _accounts(p: Profile, who: str = "applicant") -> list:
    """청약통장: 공고 원문상 대부분 '신청자 본인 명의'만 인정(배우자 통장 불인정).
    who='either' → 본인·배우자 중 1인(행복주택 입주 전 가입 요건), who='couple' → 부부 합산(미리내집 가점)."""
    if who in ("either", "couple"):
        return list(p.subscription)
    return [a for a in p.subscription if a.holder == "applicant"]


def _account(p: Profile, who: str = "applicant"):
    accs = _accounts(p, who)
    return max(accs, key=lambda a: (a.payments or 0)) if accs else None


def check_subscription(p: Profile, prog: dict, on: date) -> CheckResult | None:
    rq = prog.get("subscription") or {}
    mode = rq.get("required")
    if not mode:
        return None
    who = rq.get("who", "applicant")
    whose = "본인·배우자 중 1인" if who == "either" else _applicant_label(p)
    accs = _accounts(p, who)
    acc = _account(p, who)
    if acc is None:
        st = "FAIL" if mode == "must" else "WARN"
        return CheckResult(item="청약통장", status=st, detail=f"{whose} 명의 통장 없음 — " + rq.get("note", ""))
    if all(a.payments is None and a.opened is None for a in accs):
        return CheckResult(item="청약통장", status="UNKNOWN", detail=f"{whose} 통장 가입일·납입회차 미입력 — " + rq.get("note", ""))
    months = _months_since_open(acc, on)
    need_n, need_m = rq.get("min_payments"), rq.get("min_months")
    if (need_n and (acc.payments or 0) < need_n) or (need_m and months is not None and months < need_m):
        st = "FAIL" if mode == "must" else "WARN"
        return CheckResult(item="청약통장", status=st, detail=f"{whose} 납입 {acc.payments}회/가입 {months or 0:.0f}개월 < 기준 {need_n}회·{need_m}개월 — {rq.get('note', '')}")
    return CheckResult(item="청약통장", status="PASS", detail=f"{whose} {acc.kind} 납입 {acc.payments}회")


def check_residence(p: Profile, prog: dict) -> CheckResult | None:
    if not (prog.get("residence") or {}).get("seoul_required"):
        return None
    if not p.current_district:
        return CheckResult(item="서울 거주", status="UNKNOWN", detail="현 거주 자치구 미입력")
    ok = p.current_district in SEOUL_GU
    return CheckResult(item="서울 거주", status="PASS" if ok else "FAIL", detail=f"현 거주: {p.current_district}")


def check_age(p: Profile, prog: dict, on: date) -> CheckResult | None:
    rng = prog.get("applicant_age")
    if not rng:
        return None
    if p.applicant.birth_date is None:
        return CheckResult(item="연령", status="UNKNOWN", detail=f"{_applicant_label(p)} 생년월일 미입력 (신청자 {rng[0]}~{rng[1]}세)")
    age = int(_years(p.applicant.birth_date, on))
    ok = rng[0] <= age <= rng[1]
    return CheckResult(item="연령", status="PASS" if ok else "FAIL",
                       detail=f"{_applicant_label(p)} 만 {age}세 → 신청자 {rng[0]}~{rng[1]}세 {'충족' if ok else '불충족'}")


# ----------------------------------------------------------------------------- rank & points (참고)
def _band(x: float | None, table: list[list[float]]) -> int:
    """table = [[threshold, points], ...] descending thresholds; x ≥ threshold → points."""
    if x is None:
        return 0
    for th, pt in table:
        if x >= th:
            return int(pt)
    return 0


def _payments(p: Profile, couple_sum: bool = False) -> int | None:
    """신청자 본인 통장 납입 인정회차. 통장 없음 → 0, 통장은 있으나 회차 미입력 → None. couple_sum: 부부 합산."""
    accs = _accounts(p, "couple" if couple_sum else "applicant")
    if not accs:
        return 0
    vals = [a.payments for a in accs if a.payments is not None]
    if not vals:
        return None
    return sum(vals) if couple_sum else max(vals)


_POINT_INPUTS = {   # 순위·가점 계산에 꼭 필요한 입력
    "buy": ("marriage_date",), "buy2": ("marriage_date",), "youth_public": ("marriage_date",),
    "national_nw": ("marriage_date", "seoul_residence_since", "payments"),
    "mirinae": ("seoul_residence_since", "payments_couple"),
    "long_jeonse": ("seoul_residence_since", "homeless_since", "applicant.birth_date", "payments"),
    "happy_sh": ("seoul_residence_since", "payments"),
    "custom_local": ("applicant.birth_date", "current_district"),
}
_INPUT_KO = {"marriage_date": "혼인신고일", "seoul_residence_since": "신청자 서울 전입일",
             "payments": "신청자 청약 납입회차", "payments_couple": "청약 납입회차",
             "homeless_since": "무주택 기산일", "applicant.birth_date": "신청자 생년월일",
             "current_district": "현 거주 자치구", "district_residence_since": "신청자 자치구 전입일"}
_KO = {"PASS": "적합", "WARN": "경계", "UNKNOWN": "미확인", "FAIL": "부적합"}
_RP_ITEM = "순위·가점(참고)"


def _missing_point_inputs(p: Profile, scheme: str, district: str | None = None) -> list[str]:
    keys = list(_POINT_INPUTS.get(scheme, ()))
    if scheme == "custom_local" and district and p.current_district == district:
        keys.append("district_residence_since")
    miss = []
    for k in keys:
        if k == "marriage_date" and p.marital_status == "engaged":
            continue
        if k == "payments":
            v = _payments(p)
        elif k == "payments_couple":
            v = _payments(p, couple_sum=True)
        elif k == "applicant.birth_date":
            v = p.applicant.birth_date
        else:
            v = getattr(p, k)
        if v is None:
            miss.append(_INPUT_KO[k])
    return miss


class RankPoints(NamedTuple):
    rank: int | str | None
    points: int
    parts: list                 # [(항목, 점수)]
    tiebreak: tuple = ()        # 동점 처리 값(클수록 우선) — 원문으로 확인한 사업만
    note: str = ""
    tb_text: str = ""           # 동점 처리 근거 표시용


def _jeonse_penalty(p: Profile, on: date) -> int:
    yj = _years(p.past_long_jeonse_contract, on)
    if yj is None:
        return 0
    return -6 if yj <= 3 else -4 if yj <= 5 else -2


def _rank_points(p: Profile, prog: dict, rules: dict, on: date, district: str | None = None):
    """→ None(배점 없음) | list[str](누락 입력) | RankPoints. 개인 항목은 모두 '신청자 본인' 값."""
    scheme = prog.get("scheme")
    if not scheme:
        return None
    miss = _missing_point_inputs(p, scheme, district)
    if miss:
        return miss
    yc = youngest_age(p, on)
    kids = minor_children(p, on)
    married_y = _years(p.marriage_date, on) if p.marital_status == "married" else 0.0
    seoul_y = _years(p.seoul_residence_since, on)
    pay = _payments(p)
    rank = None
    tiebreak: tuple = ()
    note = tb_text = ""
    if scheme in ("buy", "buy2", "youth_public"):
        newborn = p.pregnant or any(_years(d, on) <= 2 for d in p.children_birth_dates)
        within = married_y is not None and married_y <= 7
        if newborn and (within or p.marital_status == "engaged"):
            rank = 1
        elif kids and (within or p.marital_status == "engaged"):
            rank = 2
        elif within or p.marital_status == "engaged":
            rank = 3
        elif yc is not None and yc <= 6:
            rank = 4
        elif scheme in ("buy2", "youth_public"):
            rank = 5
        w = {"수급": 3, "차상위": 2}.get(p.welfare_status, 0)
        c = _band(len(p.children_birth_dates) + (1 if p.pregnant else 0), [[3, 4], [2, 3], [1, 2]])
        s = _band(pay, [[24, 3], [12, 2], [6, 1]])
        r = _band(seoul_y, [[5, 3], [3, 2], [0, 1]])
        d = 2 if p.disability_or_merit else 0
        f = 1 if p.supports_parent_65 else 0
        parts = [("수급", w), ("자녀", c), ("청약", s), ("서울거주", r), ("장애", d), ("부양", f)]
    elif scheme == "national_nw":
        if yc is not None and yc < 2:
            rank = 1
        elif kids and p.marriage_date and any(d >= p.marriage_date for d in p.children_birth_dates) or p.pregnant:
            rank = 2
        else:
            rank = 3
        n = household_size(p)
        low = income_total(p) is not None and income_total(p) <= income_base(rules, n) * (50 + (10 if n == 2 else 0)) / 100
        i = 1 if low else 0
        c = _band(kids, [[3, 3], [2, 2], [1, 1]])
        r = _band(seoul_y, [[3, 3], [1, 2], [0, 1]])
        s = _band(pay, [[24, 3], [12, 2], [6, 1]])
        m = 3 if married_y is not None and married_y <= 3 else 2 if married_y is not None and married_y <= 5 else 1
        parts = [("소득50%↓", i), ("자녀", c), ("서울거주", r), ("청약", s), ("혼인기간", m)]
    elif scheme == "mirinae":
        # [원문] 미리내집 4차: 거주 = '공급 신청자'의 서울 연속 거주기간, 청약 = (예비)부부 각각의 납입인정회차 합산 가능
        r = _band(seoul_y, [[10, 5], [7, 4], [5, 3], [3, 2], [0, 1]])
        s = _band(_payments(p, couple_sum=True), [[120, 5], [84, 4], [60, 3], [36, 2], [0, 1]])
        parts = [("서울거주(신청자)", r), ("청약(부부합산)", s), ("감점", _jeonse_penalty(p, on))]
    elif scheme == "long_jeonse":
        acc = _account(p)
        months = _months_since_open(acc, on)
        if acc and (acc.payments or 0) >= 24 and (months or 0) >= 24:
            rank = 1
        elif acc and (acc.payments or 0) >= 6 and (months or 0) >= 6:
            rank = 2
        else:
            rank = 3
        tbl = [[10, 5], [7, 4], [5, 3], [3, 2], [0, 1]]
        r = _band(seoul_y, tbl)
        h = _band(_years(p.homeless_since, on), tbl)
        g = _band(_years(p.applicant.birth_date, on), [[50, 5], [45, 4], [40, 3], [35, 2], [0, 1]])
        f = _band(household_size(p) - 1, [[5, 5], [4, 4], [3, 3], [2, 2], [1, 1]])
        s = _band(pay, [[96, 5], [84, 4], [72, 3], [60, 2], [24, 1]])
        parts = [("서울거주", r), ("무주택", h), ("나이", g), ("부양", f), ("청약", s), ("감점", _jeonse_penalty(p, on))]
    elif scheme == "happy_sh":
        # [원문] SH 행복주택: 우선공급 배점은 신청자 본인의 주택청약종합저축 및 거주지 기준(배우자 통장 불인정)
        r = 3 if (seoul_y or 0) >= 3 else (1 if seoul_y is not None else 0)
        acc = _account(p)
        months = _months_since_open(acc, on)
        s = 3 if acc and (acc.payments or 0) >= 24 and (months or 0) >= 24 else 1 if acc and (acc.payments or 0) >= 6 else 0
        rank = "우선(2세 미만 자녀)" if (yc is not None and yc < 2) else None
        parts = [("서울3년", r), ("청약", s)]
    elif scheme == "custom_local":
        # [원문] SH 강북구 맞춤형(2026-10-26) p.9·12: 1순위 해당 구민, 2순위 그 외 서울시민.
        # 배점 = 신청자 구 연속 거주(1순위만) + 신청자 연령 + 수급 + 자녀(태아 포함 미성년) + 장애.
        # 동점: 최종 전입일 빠른 순(1순위 구, 2순위 서울) → 신청자 연령 많은 순 → 미성년 자녀 많은 순.
        in_gu = bool(district) and p.current_district == district
        rank = 1 if in_gu else (2 if p.current_district in SEOUL_GU else None)
        res_y = _years(p.district_residence_since, on) if in_gu else seoul_y
        age = _years(p.applicant.birth_date, on)
        r = _band(res_y, [[5, 3], [3, 2], [0, 1]]) if in_gu else 0
        g = _band(age, [[35, 3], [30, 2], [0, 1]])
        w = {"수급": 3, "차상위": 2}.get(p.welfare_status, 0)
        c = _band(kids, [[3, 3], [2, 2], [1, 1]])
        d = 2 if p.disability_or_merit else 0
        parts = [(f"{district if in_gu else '자치구'} 거주", r), ("연령", g), ("수급", w), ("자녀", c), ("장애", d)]
        tiebreak = (round(res_y or 0.0, 3), round(age or 0.0, 3))
        moved = p.district_residence_since if in_gu else p.seoul_residence_since
        tb_text = f"{'구' if in_gu else '서울'} 전입 {moved or '?'}·생년월일 {p.applicant.birth_date}"
        note = f"{district or '해당 구'} 공고 배점표 기준(구별 공고마다 다를 수 있음)"
    else:
        return None
    return RankPoints(rank, sum(v for _, v in parts), parts, tiebreak, note, tb_text)


def _rp_text(rp: RankPoints) -> str:
    rk = f"예상 {rp.rank}순위 · " if isinstance(rp.rank, int) else (f"{rp.rank} · " if rp.rank else "")
    return f"{rk}가점 {rp.points}점 ({', '.join(f'{k}{v}' for k, v in rp.parts)})" + (f" · {rp.note}" if rp.note else "")


def rank_and_points(p: Profile, prog: dict, rules: dict, on: date, district: str | None = None) -> CheckResult | None:
    rp = _rank_points(p, prog, rules, on, district)
    if rp is None:
        return None
    if isinstance(rp, list):
        return CheckResult(item=_RP_ITEM, status="UNKNOWN", detail="입력 부족: " + ", ".join(rp))
    return CheckResult(item=_RP_ITEM, status="PASS", detail=_rp_text(rp))


def _evaluate(p: Profile, prog: dict, rules: dict, on: date, district: str | None = None):
    checks: list[CheckResult] = [check_target(p, prog, on)]
    checks += check_homeless(p, prog, on)
    checks += check_tiers(p, prog, rules, on)
    for c in (check_soft_assets(p, prog), check_subscription(p, prog, on), check_residence(p, prog),
              check_age(p, prog, on)):
        if c:
            checks.append(c)
    if p.currently_in_public_rental:
        checks.append(CheckResult(item="중복입주", status="WARN", detail="현재 공공임대 거주: 중복입주 제한 확인"))
    if prog.get("rules_verified") is False:
        checks.append(CheckResult(item="규칙", status="UNKNOWN", detail=prog.get("verify_note", "기준값 공고문 재확인 필요")))
    worst = max(checks, key=lambda c: CHECK_ORDER[c.status]).status
    rp = _rank_points(p, prog, rules, on, district)
    if rp is not None:
        checks.append(CheckResult(item=_RP_ITEM, status="UNKNOWN", detail="입력 부족: " + ", ".join(rp))
                      if isinstance(rp, list) else CheckResult(item=_RP_ITEM, status="PASS", detail=_rp_text(rp)))
    return worst, checks, rp


def evaluate(p: Profile, prog: dict, rules: dict, on: date, district: str | None = None) -> tuple[str, list[CheckResult]]:
    worst, checks, _ = _evaluate(p, prog, rules, on, district)
    return worst, checks


# ----------------------------------------------------------------------------- 누구 명의로 신청할지
def person_inputs(p: Profile, holder: str) -> list[str]:
    """개인별 항목 중 입력된 것(holder: applicant | spouse)."""
    if holder == "applicant":
        b, s, d = p.applicant.birth_date, p.seoul_residence_since, p.district_residence_since
    else:
        b, s, d = p.spouse.birth_date, p.spouse_seoul_residence_since, p.spouse_district_residence_since
    acc = any(a.holder == holder and (a.payments is not None or a.opened is not None) for a in p.subscription)
    return [k for k, v in (("생년월일", b), ("서울 전입일", s), ("자치구 전입일", d), ("청약통장", acc)) if v]


def has_personal_criteria(prog: dict) -> bool:
    """신청자 개인 값(연령·본인 명의 청약통장·거주기간)이 자격이나 순위·가점에 쓰이는 사업인가."""
    sub = prog.get("subscription") or {}
    return bool(prog.get("scheme") or prog.get("applicant_age")
                or (sub.get("required") and sub.get("who", "applicant") != "either"))


def _role_key(worst: str, checks: list[CheckResult], rp) -> tuple:
    """작을수록 유리: 자격 상태 → 순위 → 가점 → 비적합 항목 수 → 동점 처리 값."""
    n = Counter(c.status for c in checks if c.item != _RP_ITEM)
    if isinstance(rp, RankPoints):
        rank = rp.rank if isinstance(rp.rank, int) else (0 if rp.rank else 50)
        known, pts, tb = 0, -rp.points, tuple(-x for x in rp.tiebreak)
    else:
        rank, known, pts, tb = 50, (1 if isinstance(rp, list) else 0), 0, ()
    return (CHECK_ORDER[worst], rank, known, pts, n["FAIL"], n["UNKNOWN"], n["WARN"]) + tb


def _role_reasons(win, lose, wn: str, ln: str) -> list[str]:
    (_, cw, rw), (_, cl, rl) = win, lose
    out = []
    dl = {c.item: c for c in cl if c.item != _RP_ITEM}
    for c in cw:
        o = dl.get(c.item)
        if c.item != _RP_ITEM and o and o.status != c.status:
            out.append(f"{c.item}: {wn} {_KO[c.status]} / {ln} {_KO[o.status]}({o.detail.split(' — ')[0][:50]})")
    if isinstance(rw, RankPoints) and isinstance(rl, RankPoints):
        if rw.rank != rl.rank and (isinstance(rw.rank, int) or isinstance(rl.rank, int)):
            out.append(f"예상 순위 {wn} {rw.rank} vs {ln} {rl.rank}")
        if rw.points != rl.points:
            diff = [f"{k} {a} vs {b}" for (k, a), (_, b) in zip(rw.parts, rl.parts) if a != b]
            out.append(f"가점 {wn} {rw.points} vs {ln} {rl.points}" + (f" ({', '.join(diff)})" if diff else ""))
        elif rw.tiebreak != rl.tiebreak:
            out.append(f"가점 {rw.points}점 동점 → 최종 전입일 빠른 순·연령 많은 순: {wn} {rw.tb_text} vs {ln} {rl.tb_text}")
    elif isinstance(rl, list) and isinstance(rw, RankPoints):
        out.append(f"{ln} 기준 가점 입력 부족({', '.join(rl)})")
    return out


def evaluate_roles(p: Profile, prog: dict, rules: dict, on: date, district: str | None = None):
    """나·배우자를 각각 신청자로 판정해 유리한 쪽 선택 → (worst, checks, role, note).

    role: "me" | "spouse" | "either". 소득·자산·무주택은 세대 기준이라 같고,
    연령·본인 명의 청약통장·거주기간(서울/자치구)·무주택 기산일(만30세)은 신청자 본인 값으로 달라진다.
    """
    na, nb = p.applicant.name or "나", p.spouse.name or "배우자"
    a = _evaluate(p, prog, rules, on, district)
    if not has_personal_criteria(prog):
        return a[0], a[1], "either", "누가 신청해도 동일 — 신청자 개인 기준(연령·본인 명의 청약통장·거주기간) 없음"
    if not person_inputs(p, "spouse"):
        return a[0], a[1], "me", f"{nb} 개인 항목(생년월일·서울 전입일·청약통장) 미입력 → {na} 기준으로만 판정"
    b = _evaluate(swap_roles(p), prog, rules, on, district)
    ka, kb = _role_key(*a), _role_key(*b)
    if ka == kb:
        return a[0], a[1], "either", "누가 신청해도 동일 — 자격·순위·가점 같음"
    win, lose, role, wn, ln = (a, b, "me", na, nb) if ka < kb else (b, a, "spouse", nb, na)
    reasons = _role_reasons(win, lose, wn, ln)
    head = f"{wn} 명의로만 자격 충족" if (lose[0] == "FAIL" and win[0] != "FAIL") else f"{wn} 명의 유리"
    if not person_inputs(p, "applicant" if role == "spouse" else "spouse"):
        reasons.append(f"{ln} 개인 항목 미입력")
    return win[0], win[1], role, head + (" — " + "; ".join(reasons) if reasons else "")
