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

from datetime import date

from .geo import SEOUL_GU
from .models import CHECK_ORDER, CheckResult, Profile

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


def _best_account(p: Profile):
    return max(p.subscription, key=lambda a: (a.payments or 0)) if p.subscription else None


def check_subscription(p: Profile, prog: dict, on: date) -> CheckResult | None:
    rq = prog.get("subscription") or {}
    mode = rq.get("required")
    if not mode:
        return None
    acc = _best_account(p)
    if acc is None:
        st = "FAIL" if mode == "must" else "WARN"
        return CheckResult(item="청약통장", status=st, detail="미보유/미입력 — " + rq.get("note", ""))
    if all(a.payments is None and a.opened is None for a in p.subscription):
        return CheckResult(item="청약통장", status="UNKNOWN", detail="가입일·납입회차 미입력 — " + rq.get("note", ""))
    months = _months_since_open(acc, on)
    need_n, need_m = rq.get("min_payments"), rq.get("min_months")
    if (need_n and (acc.payments or 0) < need_n) or (need_m and months is not None and months < need_m):
        st = "FAIL" if mode == "must" else "WARN"
        return CheckResult(item="청약통장", status=st, detail=f"납입 {acc.payments}회/가입 {months or 0:.0f}개월 < 기준 {need_n}회·{need_m}개월 — {rq.get('note', '')}")
    return CheckResult(item="청약통장", status="PASS", detail=f"{acc.kind} 납입 {acc.payments}회")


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
    ages = [int(_years(w.birth_date, on)) for w in (p.applicant, p.spouse) if w.birth_date]
    if not ages:
        return CheckResult(item="연령", status="UNKNOWN", detail=f"생년월일 미입력 (신청자 {rng[0]}~{rng[1]}세)")
    ok = [a for a in ages if rng[0] <= a <= rng[1]]
    return CheckResult(item="연령", status="PASS" if ok else "FAIL",
                       detail=f"부부 나이 {ages} → 신청자 {rng[0]}~{rng[1]}세 " + ("충족(해당자 명의로 신청)" if ok else "불충족"))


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
    vals = [a.payments for a in p.subscription if a.payments is not None]
    if not vals:
        return None
    return sum(vals) if couple_sum else max(vals)


_POINT_INPUTS = {   # 순위·가점 계산에 꼭 필요한 입력
    "buy": ("marriage_date",), "buy2": ("marriage_date",), "youth_public": ("marriage_date",),
    "national_nw": ("marriage_date", "seoul_residence_since", "payments"),
    "mirinae": ("seoul_residence_since", "payments"),
    "long_jeonse": ("seoul_residence_since", "homeless_since", "applicant.birth_date", "payments"),
    "happy_sh": ("seoul_residence_since", "payments"),
}
_INPUT_KO = {"marriage_date": "혼인신고일", "seoul_residence_since": "서울 전입일", "payments": "청약 납입회차",
             "homeless_since": "무주택 기산일", "applicant.birth_date": "생년월일"}


def _missing_point_inputs(p: Profile, scheme: str) -> list[str]:
    miss = []
    for k in _POINT_INPUTS.get(scheme, ()):
        if k == "marriage_date" and p.marital_status == "engaged":
            continue
        if k == "payments":
            v = _payments(p)
        elif k == "applicant.birth_date":
            v = p.applicant.birth_date
        else:
            v = getattr(p, k)
        if v is None:
            miss.append(_INPUT_KO[k])
    return miss


def rank_and_points(p: Profile, prog: dict, rules: dict, on: date) -> CheckResult | None:
    scheme = prog.get("scheme")
    if not scheme:
        return None
    miss = _missing_point_inputs(p, scheme)
    if miss:
        return CheckResult(item="순위·가점(참고)", status="UNKNOWN", detail="입력 부족: " + ", ".join(miss))
    yc = youngest_age(p, on)
    kids = minor_children(p, on)
    married_y = _years(p.marriage_date, on) if p.marital_status == "married" else 0.0
    seoul_y = _years(p.seoul_residence_since, on)
    pay = _payments(p)
    parts: list[str] = []
    rank = None
    pts = 0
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
        pts = w + c + s + r + d + f
        parts = [f"수급{w}", f"자녀{c}", f"청약{s}", f"서울거주{r}", f"장애{d}", f"부양{f}"]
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
        pts = i + c + r + s + m
        parts = [f"소득50%↓{i}", f"자녀{c}", f"서울거주{r}", f"청약{s}", f"혼인기간{m}"]
    elif scheme == "mirinae":
        sy = (seoul_y or 0) + (_years(p.spouse_seoul_residence_since, on) or 0)   # 부부 합산(FAQ)
        r = _band(sy if (seoul_y is not None or p.spouse_seoul_residence_since) else None,
                  [[10, 5], [7, 4], [5, 3], [3, 2], [0, 1]])
        s = _band(_payments(p, couple_sum=True), [[120, 5], [84, 4], [60, 3], [36, 2], [0, 1]])
        pen = 0
        yj = _years(p.past_long_jeonse_contract, on)
        if yj is not None:
            pen = -6 if yj <= 3 else -4 if yj <= 5 else -2
        pts = r + s + pen
        parts = [f"서울거주(부부합산){r}", f"청약(부부합산){s}", f"감점{pen}"]
    elif scheme == "long_jeonse":
        acc = _best_account(p)
        months = _months_since_open(acc, on)
        if acc and (acc.payments or 0) >= 24 and (months or 0) >= 24:
            rank = 1
        elif acc and (acc.payments or 0) >= 6 and (months or 0) >= 6:
            rank = 2
        else:
            rank = 3
        tbl = [[10, 5], [7, 4], [5, 3], [3, 2], [0, 1]]
        a_age = _years(p.applicant.birth_date, on)
        r = _band(seoul_y, tbl)
        h = _band(_years(p.homeless_since, on), tbl)
        g = _band(a_age, [[50, 5], [45, 4], [40, 3], [35, 2], [0, 1]])
        dep = household_size(p) - 1
        f = _band(dep, [[5, 5], [4, 4], [3, 3], [2, 2], [1, 1]])
        s = _band(pay, [[96, 5], [84, 4], [72, 3], [60, 2], [24, 1]])
        pen = 0
        yj = _years(p.past_long_jeonse_contract, on)
        if yj is not None:
            pen = -6 if yj <= 3 else -4 if yj <= 5 else -2
        pts = r + h + g + f + s + pen
        parts = [f"서울거주{r}", f"무주택{h}", f"나이{g}", f"부양{f}", f"청약{s}", f"감점{pen}"]
    elif scheme == "happy_sh":
        r = 3 if (seoul_y or 0) >= 3 else (1 if seoul_y is not None else 0)
        acc = _best_account(p)
        months = _months_since_open(acc, on)
        s = 3 if acc and (acc.payments or 0) >= 24 and (months or 0) >= 24 else 1 if acc and (acc.payments or 0) >= 6 else 0
        rank = "우선(2세 미만 자녀)" if (yc is not None and yc < 2) else None
        pts = r + s
        parts = [f"서울3년{r}", f"청약{s}"]
    else:
        return None
    rk = f"예상 {rank}순위 · " if isinstance(rank, int) else (f"{rank} · " if rank else "")
    return CheckResult(item="순위·가점(참고)", status="PASS", detail=f"{rk}가점 {pts}점 ({', '.join(parts)})")


def evaluate(p: Profile, prog: dict, rules: dict, on: date) -> tuple[str, list[CheckResult]]:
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
    rp = rank_and_points(p, prog, rules, on)
    if rp:
        checks.append(rp)
    return worst, checks
