"""Data models. Money is integer KRW (원); areas are m² (전용면적)."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

Check = Literal["PASS", "WARN", "UNKNOWN", "FAIL"]   # ordered best -> worst
CHECK_ORDER = {"PASS": 0, "WARN": 1, "UNKNOWN": 2, "FAIL": 3}


# --------------------------------------------------------------------------- notices
class Attachment(BaseModel):
    name: str
    url: str
    kind: Optional[str] = None          # 첨부 구분(예: 공고문(PDF), 주택목록)
    local_path: Optional[str] = None    # 다운로드된 로컬 파일


class RentOption(BaseModel):
    deposit: int                     # 임대보증금 (원)
    monthly: int                     # 월임대료 (원)
    label: Optional[str] = None      # e.g. "보증금 50%"
    converted: bool = False          # 월세→보증금 전환으로 만든 옵션
    base_deposit: Optional[int] = None
    base_monthly: Optional[int] = None


class Unit(BaseModel):
    complex_name: Optional[str] = None
    address: Optional[str] = None
    district: Optional[str] = None
    station_hint: Optional[str] = None      # text in notice, e.g. "효창공원앞역 3번 출구"
    unit_type: Optional[str] = None         # 주택형/타입
    exclusive_area_m2: Optional[float] = None
    rooms: Optional[int] = None
    target_group: Optional[str] = None      # 신혼부부 / 청년 / ...
    supply_kind: Optional[str] = None       # 특별공급 / 일반공급 / 우선 / ...
    count: Optional[int] = None
    options: list[RentOption] = Field(default_factory=list)
    lat: Optional[float] = None
    lon: Optional[float] = None
    nearest_station: Optional[str] = None
    station_dist_m: Optional[float] = None  # straight-line
    walk_min_est: Optional[float] = None


class Notice(BaseModel):
    uid: str                                  # "<source>:<native id>"
    source: str                               # seoul_housing_sh | seoul_housing_lh | soco
    operator: str                             # SH | LH | 민간(청년안심) | 서울시
    title: str
    category: Optional[str] = None            # 청약유형 / 공고 세부유형명 (site label)
    policy_ids: list[str] = Field(default_factory=list)
    program: Optional[str] = None             # normalized key (config/rules.yaml)
    region: Optional[str] = None              # 시도
    district: Optional[str] = None            # 자치구 if single
    district_candidates: list[str] = Field(default_factory=list)
    citywide: bool = False                    # 여러 자치구에 걸친 공고
    posted: Optional[date] = None
    deadline: Optional[date] = None
    announce: Optional[date] = None
    status: Optional[str] = None
    url: Optional[str] = None
    attachments: list[Attachment] = Field(default_factory=list)
    units: list[Unit] = Field(default_factory=list)
    detail_fetched: bool = False
    detail_blocked: bool = False              # original site geo-blocked from this runner
    extra: dict[str, str] = Field(default_factory=dict)   # 출처별 식별자(LH: SPL_INF_TP_CD 등)
    notes: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- profile (inputs)
class Person(BaseModel):
    name: Optional[str] = None                # 리포트 표시용(예: 나, 배우자)
    birth_date: Optional[date] = None
    monthly_income: Optional[int] = None      # 세전 월평균소득(원). 연소득/12
    employed: Optional[bool] = None           # 소득 활동 여부 (맞벌이 판정)


class SubscriptionAccount(BaseModel):
    holder: Literal["applicant", "spouse"] = "applicant"
    kind: str = "주택청약종합저축"
    opened: Optional[date] = None
    payments: Optional[int] = None            # 납입 인정 회차
    recognized_amount: Optional[int] = None   # 납입 인정 금액(원)


class Profile(BaseModel):
    applicant: Person = Field(default_factory=Person)
    spouse: Person = Field(default_factory=Person)
    marital_status: Literal["married", "engaged"] = "married"
    marriage_date: Optional[date] = None      # 혼인신고일(예정일)
    children_birth_dates: list[date] = Field(default_factory=list)
    pregnant: bool = False                    # 태아 → 다수 사업에서 자녀로 인정
    other_members: int = 0                    # 부부·자녀 외 세대원 수(직계존속 등)
    other_members_monthly_income: int = 0
    all_members_homeless: Optional[bool] = None   # 무주택세대구성원 전원 무주택
    homeless_since: Optional[date] = None     # 신청자 무주택기간 기산일(장기전세 가점)
    owns_presale_right: Optional[bool] = None # 분양권·입주권 보유
    ever_owned_home: Optional[bool] = None    # 부부 중 누구라도 주택 소유 이력
    last_home_disposal_date: Optional[date] = None  # 마지막 주택 처분일(미리내집: 5년 계속 무주택)
    past_long_jeonse_contract: Optional[date] = None  # 과거 장기전세 계약일(감점)
    total_assets: Optional[int] = None        # 부동산+자동차+금융+기타 - 부채(원)
    cash_assets: Optional[int] = None         # 보증금에 쓸 수 있는 현금성 자산(원)
    monthly_net_income: Optional[int] = None  # 부부합산 월 실수령액(원) — 예산 비율 계산용
    gross_monthly_income: Optional[int] = None  # 부부합산(+세대원) 세전 월소득 — 있으면 개인별 소득보다 우선
    dual_earner: Optional[bool] = None        # 맞벌이(부부 모두 근로·사업소득) — 있으면 개인별 소득보다 우선
    car_value: Optional[int] = None           # 자동차가액(원), 가장 비싼 1대 기준 아님 → 합산 규정 확인
    subscription: list[SubscriptionAccount] = Field(default_factory=list)
    current_district: Optional[str] = None
    seoul_residence_since: Optional[date] = None          # 신청자 서울 최종 전입일(연속)
    spouse_seoul_residence_since: Optional[date] = None   # 배우자 (미리내집: 부부 합산)
    district_residence_since: Optional[date] = None        # 신청자 현 자치구 연속 거주 시작
    spouse_district_residence_since: Optional[date] = None
    welfare_status: Literal["none", "수급", "차상위"] = "none"
    supports_parent_65: bool = False
    currently_in_public_rental: bool = False
    disability_or_merit: bool = False


# --------------------------------------------------------------------------- preferences
class Budget(BaseModel):
    """월 주거비 모델: cost = 월세 + 대출이자 + 관리비,  대출 = max(0, 보증금 − 자기자금).

    대출 상품 선택: ① 신혼 버팀목(보증금 ≤ policy_deposit_cap, 대출 ≤ min(policy_loan_cap, LTV·보증금))
                   ② 시중은행(대출 ≤ min(bank_loan_cap, LTV·보증금))  ③ 둘 다 불가 → 자금 부족.
    """
    equity: Optional[int] = None                  # 보증금 투입 자기자금. None → profile.cash_assets − reserve − moving_cost
    reserve: int = 20_000_000                     # 비상금(보증금에 넣지 않음)
    moving_cost: int = 5_000_000                  # 이사·입주비
    target_cost_ratio: float = 0.20               # 권장 월 주거비 / 월 실수령
    max_cost_ratio: float = 0.25                  # 상한
    mgmt_fee: int = 150_000                       # 관리비 추정
    # 신혼 버팀목 기본금리표: [부부합산 연소득 상한, [보증금 ≤0.5억, ≤1억, ≤1.5억, 1.5억 초과]]
    policy_rate_grid: list = Field(default_factory=lambda: [
        [20_000_000, [0.019, 0.020, 0.021, 0.022]],
        [40_000_000, [0.022, 0.023, 0.024, 0.025]],
        [60_000_000, [0.026, 0.027, 0.028, 0.029]],
        [75_000_000, [0.030, 0.031, 0.032, 0.033]]])
    policy_deposit_bands: list = Field(default_factory=lambda: [50_000_000, 100_000_000, 150_000_000])
    policy_income_annual: Optional[int] = None    # 세전 부부합산 연소득 (None → profile에서 계산, 없으면 보수적 최상위 구간)
    repayment_years: int = 10                     # 원리금균등 상환 가정 기간(표시용·amortized 점수용)
    score_basis: Literal["interest", "amortized"] = "interest"   # 점수에 쓸 월 납입: 이자만 | 원리금
    policy_loan_cap: int = 250_000_000            # 신혼 버팀목 수도권 한도
    policy_deposit_cap: int = 400_000_000         # 신혼 버팀목 대상 보증금 상한(수도권)
    bank_loan_rate: float = 0.040                 # 시중은행 전세대출(HF/HUG 보증) 가정
    bank_loan_cap: int = 400_000_000              # HF 전세자금보증 최대
    loan_ltv: float = 0.8                         # 보증금 대비 대출 비율 상한
    target_monthly_cost: Optional[int] = None     # 권장 월 주거비
    max_monthly_cost: Optional[int] = None        # 상한 월 주거비
    # 자기자금 미입력 시 상대평가용: 월 환산비용 = 월세 + 보증금 × opportunity_rate / 12
    opportunity_rate: float = 0.04

    def policy_rate(self, deposit: int) -> float | None:
        """신혼 버팀목 기본금리. 연소득이 표 상한(7,500만) 초과면 None(대상 아님)."""
        inc = self.policy_income_annual
        rows = sorted(self.policy_rate_grid, key=lambda r: r[0])
        if inc is None:
            rates = rows[-1][1]                    # 소득 미상 → 가장 높은 금리 구간(보수적)
        else:
            row = next((r for r in rows if inc <= r[0]), None)
            if row is None:
                return None
            rates = row[1]
        k = sum(1 for b in self.policy_deposit_bands if deposit > b)
        return rates[min(k, len(rates) - 1)]

    def resolve(self, profile: "Profile") -> None:
        """Fill equity / monthly cost limits from the (git-ignored) profile when not set explicitly."""
        a, s_ = profile.applicant.monthly_income, profile.spouse.monthly_income
        if self.policy_income_annual is None:
            if profile.gross_monthly_income is not None:
                self.policy_income_annual = profile.gross_monthly_income * 12
            elif a is not None and s_ is not None:
                self.policy_income_annual = (a + s_) * 12   # 세전 월소득 × 12
        if self.equity is None and profile.cash_assets is not None:
            self.equity = max(0, profile.cash_assets - self.reserve - self.moving_cost)
        if profile.monthly_net_income:
            if self.target_monthly_cost is None:
                self.target_monthly_cost = int(profile.monthly_net_income * self.target_cost_ratio)
            if self.max_monthly_cost is None:
                self.max_monthly_cost = int(profile.monthly_net_income * self.max_cost_ratio)



class Preferences(BaseModel):
    excluded_districts: list[str] = Field(default_factory=list)
    include_regions: list[str] = Field(default_factory=lambda: ["서울특별시"])
    include_cities: list[str] = Field(default_factory=list)   # 서울 외 지역은 제목에 이 시 이름이 있을 때만 포함
    max_walk_min: float = 15
    walk_speed_m_per_min: float = 75          # 4.5 km/h
    circuity: float = 1.3                     # 직선거리 → 보행 경로 보정계수
    min_area_m2: float = 39
    min_rooms: int = 2
    budget: Budget = Field(default_factory=Budget)
    hard_exclude_districts: bool = True
    include_private_youth_safe: bool = True   # 청년안심주택 민간임대(공공지원민간임대)
    weights: dict[str, float] = Field(default_factory=dict)
    program_priority: dict[str, float] = Field(default_factory=dict)
    deadline_alert_days: int = 7


# --------------------------------------------------------------------------- evaluation
class CheckResult(BaseModel):
    item: str
    status: Check
    detail: str


class Evaluation(BaseModel):
    uid: str
    eligibility: Check
    checks: list[CheckResult]
    fit_score: float                          # 0..100
    components: dict[str, float]
    flags: list[str] = Field(default_factory=list)
    best_unit: Optional[Unit] = None
    excluded_reason: Optional[str] = None
    applicant_role: Optional[str] = None      # "me" | "spouse" | "either"
    role_note: Optional[str] = None           # 누구 명의로 신청하면 유리한지와 근거



# --------------------------------------------------------------------------- compact profile.yaml loader
def _years_after(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:                      # 2/29
        return d.replace(year=d.year + years, day=28)


def load_profile(d: dict) -> Profile:
    """config/profile.yaml (묶음 형식) → Profile. 예전 평면 형식도 그대로 받는다.

    묶음: household / income / assets / housing / me(=applicant, 기본 신청자) / spouse / extras.
    개인별(me·spouse): name, birth_date, seoul_since, district_since, subscription{opened, payments}.
    자동 계산: total_assets(없으면 cash), homeless_since(만30세·혼인일 중 빠른 날, 처분 이력 있으면 처분일 이후).
    """
    d = dict(d or {})
    if not any(k in d for k in ("household", "income", "assets", "housing", "extras")):
        return Profile(**d)                 # legacy flat format
    hh, inc, ast = d.get("household") or {}, d.get("income") or {}, d.get("assets") or {}
    hs, ex = d.get("housing") or {}, d.get("extras") or {}
    ap, sp = d.get("me") or d.get("applicant") or {}, d.get("spouse") or {}
    subs = []
    for holder, person in (("applicant", ap), ("spouse", sp)):
        sub = person.get("subscription")
        if sub:
            subs.append({"holder": holder, "opened": sub.get("opened"), "payments": sub.get("payments")})
    homeless = hs.get("homeless")
    sold = hs.get("last_home_sold")
    ever = None if sold is None else (str(sold).strip().lower() != "never")
    out = Profile(
        applicant=Person(name=ap.get("name") or "나", birth_date=ap.get("birth_date")),
        spouse=Person(name=sp.get("name") or "배우자", birth_date=sp.get("birth_date")),
        marital_status=hh.get("marital_status", "married"),
        marriage_date=hh.get("marriage_date"),
        children_birth_dates=hh.get("children_birth_dates") or [],
        pregnant=bool(hh.get("pregnant", False)),
        other_members=int(hh.get("other_members") or 0),
        current_district=hh.get("current_district"),
        gross_monthly_income=inc.get("gross_monthly"),
        monthly_net_income=inc.get("net_monthly"),
        dual_earner=inc.get("dual_earner"),
        cash_assets=ast.get("cash"),
        total_assets=ast.get("total") if ast.get("total") is not None else ast.get("cash"),
        car_value=ast.get("car_value"),
        all_members_homeless=homeless,
        owns_presale_right=(False if homeless else None),
        ever_owned_home=ever,
        last_home_disposal_date=(sold if ever else None),
        past_long_jeonse_contract=hs.get("past_long_jeonse_contract"),
        seoul_residence_since=ap.get("seoul_since"),
        spouse_seoul_residence_since=sp.get("seoul_since"),
        district_residence_since=ap.get("district_since"),
        spouse_district_residence_since=sp.get("district_since"),
        subscription=subs,
        welfare_status=ex.get("welfare_status", "none"),
        supports_parent_65=bool(ex.get("supports_parent_65", False)),
        disability_or_merit=bool(ex.get("disability_or_merit", False)),
        currently_in_public_rental=bool(ex.get("currently_in_public_rental", False)),
    )
    out.homeless_since = derive_homeless_since(out)
    return out


def derive_homeless_since(p: Profile) -> Optional[date]:
    """무주택기간 기산일(주택공급규칙 별표1): 신청자 만30세 또는 그 전 혼인신고일, 소유 이력이 있으면 처분일 이후."""
    starts = []
    if p.applicant.birth_date:
        starts.append(_years_after(p.applicant.birth_date, 30))
    if p.marriage_date:
        starts.append(p.marriage_date)
    if not starts:
        return p.homeless_since
    base = min(starts)
    if p.ever_owned_home and p.last_home_disposal_date:
        base = max(base, p.last_home_disposal_date)
    return base


def swap_roles(p: Profile) -> Profile:
    """배우자를 신청자로 바꾼 사본(개인별 항목: 생년월일·서울/자치구 거주·청약통장)."""
    q = p.model_copy(deep=True)
    q.applicant, q.spouse = p.spouse.model_copy(deep=True), p.applicant.model_copy(deep=True)
    q.applicant.name, q.spouse.name = p.spouse.name or "배우자", p.applicant.name or "나"
    q.seoul_residence_since, q.spouse_seoul_residence_since = p.spouse_seoul_residence_since, p.seoul_residence_since
    q.district_residence_since, q.spouse_district_residence_since = p.spouse_district_residence_since, p.district_residence_since
    for a in q.subscription:
        a.holder = "spouse" if a.holder == "applicant" else "applicant"
    q.homeless_since = derive_homeless_since(q)
    return q
