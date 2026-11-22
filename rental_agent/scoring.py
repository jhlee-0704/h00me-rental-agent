"""Preference fit score (0–100) = 100 · Σ wᵢ·sᵢ / Σ wᵢ, each sᵢ ∈ [0,1].

  s_elig     PASS 1 · WARN .8 · UNKNOWN .5 · FAIL 0
  s_location 1 allowed district · 0 excluded · .6 citywide/unknown (units may include allowed districts)
  s_station  walk ≤ ⅔·T → 1, linear → 0 at 5/3·T (T = max_walk_min); unknown .5; 청년안심주택 = 역세권 by rule
  s_area     ≥ A_min → 1, linear → 0 at A_min − 10 m²; unknown .5
  s_rooms    known: ≥ R_min → 1 else 0; inferred from area (≥36 → .8, 30–36 → .5, <30 → .1); unknown .5
  s_cost     equity set: cost = rent + loan interest + 관리비 (finance()); 1 at ≤ target, linear → 0 at 1.2·max;
             infeasible loan → 0. Legacy fallbacks: deposit/rent caps or rent + deposit·r/12.
  s_program  prior from preferences.program_priority
"""
from __future__ import annotations

from typing import NamedTuple

from .geo import nearest_station, station_by_name, walk_minutes
from .models import Notice, Preferences, RentOption, Unit

DEFAULT_W = {"eligibility": 0.25, "location": 0.15, "station": 0.15, "area": 0.10, "rooms": 0.10,
             "cost": 0.15, "program": 0.10}
ELIG_S = {"PASS": 1.0, "WARN": 0.8, "UNKNOWN": 0.5, "FAIL": 0.0}
YOUTH_SAFE_RADIUS_M = 350          # 역세권 청년안심주택: 역 350 m 이내 (서울시 운영기준)


def _lin(x: float, x1: float, x0: float) -> float:
    """1 at x<=x1, 0 at x>=x0, linear between (x1 < x0)."""
    if x <= x1:
        return 1.0
    if x >= x0:
        return 0.0
    return 1.0 - (x - x1) / (x0 - x1)


def s_location(district: str | None, citywide: bool, prefs: Preferences) -> float:
    if district:
        return 0.0 if district in prefs.excluded_districts else 1.0
    return 0.6 if citywide else 0.5


def unit_station(u: Unit, n: Notice, prefs: Preferences) -> None:
    """Fill nearest_station / walk_min_est from coordinates or station hint."""
    if u.walk_min_est is not None:
        return
    if u.lat is not None and u.lon is not None:
        name, d = nearest_station(u.lat, u.lon)
        u.nearest_station, u.station_dist_m = name, round(d)
        u.walk_min_est = round(walk_minutes(d, prefs.circuity, prefs.walk_speed_m_per_min), 1)
        return
    hint = u.station_hint or ""
    if n.program in ("youth_safe_public", "youth_safe_private"):
        st = hint.split()[0] if hint else None
        u.nearest_station = st
        u.station_dist_m = YOUTH_SAFE_RADIUS_M
        u.walk_min_est = round(walk_minutes(YOUTH_SAFE_RADIUS_M, prefs.circuity, prefs.walk_speed_m_per_min), 1)


def s_station(u: Unit | None, prefs: Preferences) -> float:
    if u is None or u.walk_min_est is None:
        return 0.5
    T = prefs.max_walk_min
    return _lin(u.walk_min_est, T * 2 / 3, T * 5 / 3)


def s_area(u: Unit | None, prefs: Preferences) -> float:
    if u is None or u.exclusive_area_m2 is None:
        return 0.5
    return _lin(-u.exclusive_area_m2, -prefs.min_area_m2, -(prefs.min_area_m2 - 10))


def s_rooms(u: Unit | None, prefs: Preferences) -> float:
    if u is None:
        return 0.5
    if u.rooms is not None:
        return 1.0 if u.rooms >= prefs.min_rooms else 0.0
    a = u.exclusive_area_m2
    if a is None:
        return 0.5
    return 0.8 if a >= 36 else 0.5 if a >= 30 else 0.1


class Finance(NamedTuple):
    cost: int | None              # 총 주거비(이자만): 월세 + 이자 + 관리비 (None = 자금 부족)
    cost_amortized: int | None    # 총 주거비(원리금): 월세 + 원리금균등 + 관리비
    loan: int
    product: str
    rate: float | None
    rent: int = 0
    interest: int = 0             # 월 이자(만기일시)
    payment: int = 0              # 월 원리금(repayment_years 원리금균등)
    mgmt: int = 0

    @property
    def burden(self) -> int | None:            # 월 부담금액 = 월세 + 대출 납입(이자만)
        return None if self.cost is None else self.rent + self.interest

    @property
    def burden_amortized(self) -> int | None:  # 월 부담금액 = 월세 + 대출 원리금
        return None if self.cost is None else self.rent + self.payment


def _pmt(loan: float, rate: float, months: int) -> float:
    i = rate / 12
    return loan / months if i == 0 else loan * i / (1 - (1 + i) ** -months)


def finance(o: RentOption, prefs: Preferences) -> Finance:
    """대출 = max(0, 보증금 − 자기자금). 신혼 버팀목(금리표) 우선, 불가 시 시중은행."""
    b = prefs.budget
    need = max(0, o.deposit - (b.equity or 0))
    rent, mg = int(o.monthly), int(b.mgmt_fee)
    if need == 0:
        return Finance(rent + mg, rent + mg, 0, "대출없음", None, rent, 0, 0, mg)
    n = b.repayment_years * 12
    pr = b.policy_rate(o.deposit)
    if pr is not None and o.deposit <= b.policy_deposit_cap and need <= min(b.policy_loan_cap, b.loan_ltv * o.deposit):
        r, prod = pr, f"버팀목 {pr * 100:.1f}%"
    elif need <= min(b.bank_loan_cap, b.loan_ltv * o.deposit):
        r, prod = b.bank_loan_rate, f"시중은행 {b.bank_loan_rate * 100:.1f}%(버팀목 불가)"
    else:
        return Finance(None, None, need, "자금부족", None, rent, 0, 0, mg)
    it, pm = int(need * r / 12), int(_pmt(need, r, n))
    return Finance(rent + it + mg, rent + pm + mg, need, prod, r, rent, it, pm, mg)


def max_financeable_deposit(prefs: Preferences) -> int:
    """자기자금 + 대출로 감당 가능한 최대 보증금(버팀목 우선, 불가 시 시중은행)."""
    b = prefs.budget
    eq = b.equity or 0
    ltv_cap = eq / (1 - b.loan_ltv) if b.loan_ltv < 1 else float("inf")
    if b.policy_rate(b.policy_deposit_cap) is not None:
        return int(min(eq + b.policy_loan_cap, ltv_cap, b.policy_deposit_cap))
    return int(min(eq + b.bank_loan_cap, ltv_cap))


def convert_option(o: RentOption, max_ratio: float, rate: float, prefs: Preferences,
                   step: int = 100_000) -> RentOption | None:
    """월세→보증금 전환으로 월세를 최대한 낮춘 옵션.

    ΔR ≤ max_ratio·R,  ΔD = ΔR·12/rate,  D + ΔD ≤ max_financeable_deposit(), ΔD는 10만원 단위 내림.
    """
    if o.monthly <= 0 or o.converted or not max_ratio or not rate:
        return None
    d_rule = o.monthly * max_ratio * 12 / rate
    room = max(0, max_financeable_deposit(prefs) - o.deposit)
    dD = int(min(d_rule, room) // step * step)
    if dD < step:
        return None
    dR = round(dD * rate / 12)
    capped = dD < d_rule - step
    return RentOption(deposit=o.deposit + dD, monthly=max(0, o.monthly - dR), converted=True,
                      base_deposit=o.deposit, base_monthly=o.monthly,
                      label=f"월세→보증금 전환 +{dD / 1e4:,.0f}만(연 {rate * 100:.1f}%, 한도 {max_ratio * 100:.0f}%"
                            + (", 자금한도로 일부" if capped else "") + ")")


def option_cost_score(o: RentOption, prefs: Preferences) -> float:
    b = prefs.budget
    if b.equity is not None and b.target_monthly_cost:
        f = finance(o, prefs)
        cost = f.cost_amortized if b.score_basis == "amortized" else f.cost
        if cost is None:
            return 0.0
        hi = b.max_monthly_cost or int(b.target_monthly_cost * 1.25)
        return _lin(cost, b.target_monthly_cost, hi * 1.2)      # 권장 이하 1, 상한에서 ≈0.5, 상한×1.2에서 0
    if b.jeonse_max_deposit and o.monthly <= 50_000:            # 사실상 전세형
        over = max(0.0, o.deposit / b.jeonse_max_deposit - 1)
        return _lin(over, 0.0, 0.3)
    if b.monthly_max_deposit and b.monthly_max_rent:
        over = max(0.0, o.deposit / b.monthly_max_deposit - 1, o.monthly / b.monthly_max_rent - 1)
        return _lin(over, 0.0, 0.3)
    if b.max_monthly_equivalent:
        c = o.monthly + o.deposit * b.opportunity_rate / 12
        return _lin(c / b.max_monthly_equivalent - 1, 0.0, 0.3)
    c = o.monthly + o.deposit * b.opportunity_rate / 12
    return _lin(c, 500_000, 2_000_000)


def s_cost(u: Unit | None, prefs: Preferences) -> tuple[float, RentOption | None]:
    if u is None or not u.options:
        return 0.5, None
    best = max(u.options, key=lambda o: (option_cost_score(o, prefs), -(finance(o, prefs).burden or 10**12), -o.monthly))
    return option_cost_score(best, prefs), best


def score(components: dict[str, float], prefs: Preferences) -> float:
    w = {**DEFAULT_W, **(prefs.weights or {})}
    tot = sum(w[k] for k in components)
    return round(100 * sum(w[k] * v for k, v in components.items()) / tot, 1)
