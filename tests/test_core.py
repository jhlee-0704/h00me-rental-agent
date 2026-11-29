"""Run: python3 -m unittest discover -s tests -v"""
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from rental_agent.classify import classify  # noqa: E402
from rental_agent.eligibility import evaluate, income_base, income_ratio  # noqa: E402
from rental_agent.geo import districts_in_text, walk_minutes  # noqa: E402
from rental_agent.models import Notice, Profile  # noqa: E402

RULES = yaml.safe_load((ROOT / "config" / "rules.yaml").read_text(encoding="utf-8"))


def prof(**kw):
    base = dict(applicant={"monthly_income": 3_000_000, "birth_date": "1994-03-01"},
                spouse={"monthly_income": 2_500_000, "birth_date": "1995-05-01"},
                marital_status="married", marriage_date="2025-05-01", all_members_homeless=True,
                total_assets=150_000_000, car_value=20_000_000, current_district="성동구")
    base.update(kw)
    return Profile(**base)


class TestIncome(unittest.TestCase):
    def test_base_table(self):
        self.assertEqual(income_base(RULES, 2), 5_866_270)
        self.assertEqual(income_base(RULES, 7), 9_326_985 + 2 * 579_278)
        self.assertEqual(income_base(RULES, 2, "median_income_2026"), 4_199_292)

    def test_ratio(self):
        r = income_ratio(prof(), RULES)
        self.assertAlmostEqual(r, 5_500_000 / 5_866_270 * 100, places=6)

    def test_youth_safe_public_tiers(self):
        prog = RULES["programs"]["youth_safe_public"]
        # 2인 맞벌이: B tier = (90+10)% of 5,866,270 = 5,866,270 → 5.5M passes B
        st, checks = evaluate(prof(), prog, RULES, date(2026, 11, 7))
        inc = next(c for c in checks if c.item == "소득·자산")
        self.assertIn("신혼Ⅰ-B", inc.detail)
        self.assertEqual(st, "PASS")
        # 2인 맞벌이 1,300만 → D tier (200+10)% = 12,319,167 → pass D
        st, checks = evaluate(prof(applicant={"monthly_income": 7_000_000}, spouse={"monthly_income": 6_000_000}),
                              prog, RULES, date(2026, 11, 7))
        inc = next(c for c in checks if c.item == "소득·자산")
        self.assertIn("신혼Ⅱ-D", inc.detail)

    def test_fail_and_unknown(self):
        prog = RULES["programs"]["youth_safe_public"]
        st, _ = evaluate(prof(applicant={"monthly_income": 9_000_000}, spouse={"monthly_income": 5_000_000}),
                         prog, RULES, date(2026, 11, 7))
        self.assertEqual(st, "FAIL")                      # 14.0M > 12.32M
        st, _ = evaluate(Profile(), prog, RULES, date(2026, 11, 7))
        self.assertEqual(st, "UNKNOWN")

    def test_marriage_window(self):
        prog = RULES["programs"]["happy"]
        st, _ = evaluate(prof(marriage_date="2018-01-01"), prog, RULES, date(2026, 11, 7))
        self.assertEqual(st, "FAIL")
        # 혼인 7년 초과라도 6세 이하 자녀가 있으면 행복주택 신혼 계층 인정
        st, _ = evaluate(prof(marriage_date="2018-01-01", children_birth_dates=["2022-01-01"]), prog, RULES, date(2026, 11, 7))
        self.assertNotEqual(st, "FAIL")

    def test_birth_bonus_assets(self):
        prog = RULES["programs"]["buy_nw1"]
        rich = dict(total_assets=370_000_000)
        st, _ = evaluate(prof(**rich), prog, RULES, date(2026, 11, 7))
        self.assertEqual(st, "FAIL")                      # 3.70억 > 3.45억
        st, _ = evaluate(prof(children_birth_dates=["2024-02-01"], **rich), prog, RULES, date(2026, 11, 7))
        self.assertNotEqual(st, "FAIL")                   # 출생 1명 → 3.79억

    def test_happy_two_person_dual(self):
        # 행복주택 신혼 2인 맞벌이 한도 = 5,866,270 × 130% = 7,626,151
        prog = RULES["programs"]["happy"]
        ok = prof(applicant={"monthly_income": 4_000_000}, spouse={"monthly_income": 3_600_000})
        st, _ = evaluate(ok, prog, RULES, date(2026, 11, 7))
        self.assertIn(st, ("PASS", "WARN"))
        bad = prof(applicant={"monthly_income": 4_000_000}, spouse={"monthly_income": 3_700_000})
        st, _ = evaluate(bad, prog, RULES, date(2026, 11, 7))
        self.assertEqual(st, "FAIL")


class TestGeoClassify(unittest.TestCase):
    def test_walk(self):
        self.assertAlmostEqual(walk_minutes(865, 1.3, 75), 15.0, delta=0.05)

    def test_districts(self):
        self.assertEqual(districts_in_text("서울관악봉천 H-1ㆍ2ㆍ3BL 행복주택"), ["관악구"])
        self.assertEqual(districts_in_text("서울공릉 신혼희망타운 행복주택"), ["노원구"])
        self.assertEqual(districts_in_text("강서염창 통합공공임대주택"), ["강서구"])
        self.assertEqual(districts_in_text("제51차 장기전세주택 입주자 모집공고"), [])

    def test_classify(self):
        cases = {
            "2026년 하반기 신혼·신생아 매입임대주택Ⅱ 입주자 모집공고": "buy_nw2",
            "[서울지역본부] 26년 3차 신혼·신생아 매입임대Ⅰ 예비입주자 모집공고": "buy_nw1",
            "제8차 장기전세주택2(미리내집) 입주자 모집 공고": "mirinae_apt",
            "제51차 장기전세주택 입주자 모집공고": "long_jeonse",
            "서울공릉 신혼희망타운 행복주택": "happy_nhtown",
            "[서울지역본부] 26년 3차 청년 매입임대주택 예비입주자 모집공고": "not_newlywed",
            "시흥 거모 아테라 신혼희망타운(공공분양) 입주자모집공고": "exclude_sale",
        }
        for t, want in cases.items():
            n = classify(Notice(uid="x", source="seoul_housing_sh", operator="SH", title=t, region="서울특별시"))
            self.assertEqual(n.program, want, t)


if __name__ == "__main__":
    unittest.main()


class TestPublishedLimits(unittest.TestCase):
    """엔진 산식 = 공고문/법령 공표 금액 (원 단위 반올림 일치)."""
    CASES = [  # (program, tier index, n, dual, published)
        ("happy", 0, 2, True, 7_626_151),          # LH 행복주택(2026-04-15) 2인 맞벌이 130%
        ("happy", 0, 3, False, 8_168_429),
        ("buy_nw1", 1, 2, False, 4_693_016),       # 청년안심 공공 p.36 / LH 매입Ⅰ 2인 80%
        ("buy_nw1", 1, 3, True, 7_351_586),
        ("buy_nw2", 1, 2, True, 12_319_167),       # 2인 210%
        ("buy_nw2", 1, 3, False, 10_618_958),
        ("mirinae_apt", 1, 2, False, 7_039_524),   # 미리내집 7차 60㎡이하 120%
        ("mirinae_apt", 0, 2, True, 8_799_405),    # 8차 우선배정 맞벌이 150%
        ("integrated", 1, 2, True, 7_978_655),     # 통합공공 2인 190%(중위)
        ("integrated", 1, 3, False, 8_038_554),    # 3인 150%(중위)
    ]

    def test_limits(self):
        from rental_agent.eligibility import income_base
        for prog_key, ti, n, dual, want in self.CASES:
            prog = RULES["programs"][prog_key]
            t = prog["income"][ti]
            pct = (t.get("pct_dual") if dual and t.get("pct_dual") else t["pct"]) + (prog.get("small_household_bonus") or {}).get(n, 0)
            base = income_base(RULES, n, prog.get("base", "income_base_monthly"))
            got = int(base * pct / 100 + 0.5)
            self.assertEqual(got, want, f"{prog_key} tier{ti} n={n} dual={dual}")


class TestDiscordPayloads(unittest.TestCase):
    def _res(self):
        from rental_agent.models import Evaluation, Notice, RentOption, Unit, CheckResult
        notices, evals = {}, {}
        for i in range(13):
            n = Notice(uid=f"soco:{i}", source="soco", operator="민간", title=f"공고 {i} " + "가" * 300,
                       program="youth_safe_public", region="서울특별시", district="성동구",
                       deadline=date(2026, 11, 9), url=f"https://example.org/{i}")
            u = Unit(exclusive_area_m2=45.5, district="성동구", walk_min_est=6, nearest_station="왕십리역",
                     options=[RentOption(deposit=120_000_000, monthly=1_020_000)])
            n.units = [u]
            notices[n.uid] = n
            evals[n.uid] = Evaluation(uid=n.uid, eligibility="PASS", fit_score=80 - i, components={},
                                      checks=[CheckResult(item="소득·자산", status="PASS", detail="x" * 2000)], best_unit=u,
                                      applicant_role="spouse", role_note="배우자 명의 유리 — " + "y" * 2000)
        return {"today": date(2026, 11, 7), "notices": notices, "evals": evals, "new": {"soco:0"}, "open": list(notices.values()),
                "sources": {"청년안심주택": "OK (13)"}, "mode": "kr"}

    def test_limits(self):
        from rental_agent.models import Preferences, Profile
        from rental_agent.notify import build_payloads, _embed_len
        payloads = build_payloads(self._res(), Profile(), Preferences(), RULES, "# report")
        self.assertLessEqual(len(payloads[0]["content"]), 2000)
        self.assertIn("신청 명의", payloads[0]["content"])
        self.assertNotIn("](http", payloads[0]["content"])      # 링크 미리보기 억제: ](<url>)
        last = build_payloads(self._res(), Profile(), Preferences(), RULES, "# r", notion_url="https://www.notion.so/abc")[-1]
        self.assertTrue(last["content"].startswith("# 📒 [노션에서 오늘 리포트 열기]"))   # 맨 마지막 메시지, 큰 제목
        self.assertEqual(last["embeds"][0]["url"], "https://www.notion.so/abc")
        self.assertIn("👤 신청 명의", [f["name"] for f in payloads[1]["embeds"][0]["fields"]])
        self.assertIsNotNone(payloads[0]["file"])
        embeds = [e for p in payloads[1:] for e in p["embeds"]]
        self.assertEqual(len(embeds), 13)
        for p in payloads[1:]:
            self.assertLessEqual(len(p["embeds"]), 10)
            self.assertLessEqual(sum(_embed_len(e) for e in p["embeds"]), 6000)
            for e in p["embeds"]:
                self.assertLessEqual(len(e["title"]), 256)
                self.assertTrue(all(len(f["value"]) <= 1024 for f in e["fields"]))

    def test_env_loader(self):
        import os, tempfile
        from rental_agent import env
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8") as f:
            f.write("# c\nRA_TEST_A=1\nRA_TEST_B='two'\n")
        env.load_env(Path(f.name))
        self.assertEqual(os.environ.get("RA_TEST_A"), "1")
        self.assertEqual(os.environ.get("RA_TEST_B"), "two")


class TestFinance(unittest.TestCase):
    def _prefs(self, **profile_kw):
        from rental_agent.models import Preferences
        prefs = Preferences(**yaml.safe_load((ROOT / "config" / "preferences.yaml").read_text(encoding="utf-8")))
        prefs.budget.resolve(Profile(cash_assets=150_000_000, monthly_net_income=5_000_000, **profile_kw))
        return prefs

    def test_finance_products(self):
        from rental_agent.models import RentOption
        from rental_agent.scoring import finance, option_cost_score
        prefs = self._prefs()
        self.assertEqual(prefs.budget.equity, 125_000_000)
        self.assertEqual(prefs.budget.target_monthly_cost, 1_000_000)
        f = finance(RentOption(deposit=375_000_000, monthly=0), prefs)        # 버팀목 한도 꽉 채움, 소득 미상 → 3.3%
        self.assertEqual(f.loan, 250_000_000)
        self.assertTrue(f.product.startswith("버팀목 3.3%"))
        self.assertEqual(f.cost, int(250_000_000 * 0.033 / 12 + 150_000))
        self.assertAlmostEqual(f.cost_amortized, 2_449_000 + 150_000, delta=2_000)   # 10년 원리금균등 ≈ 245만
        self.assertTrue(finance(RentOption(deposit=450_000_000, monthly=0), prefs).product.startswith("시중은행"))
        self.assertIsNone(finance(RentOption(deposit=600_000_000, monthly=0), prefs).cost)
        self.assertEqual(option_cost_score(RentOption(deposit=600_000_000, monthly=0), prefs), 0.0)
        self.assertEqual(option_cost_score(RentOption(deposit=90_250_000, monthly=399_000), prefs), 1.0)

    def test_rate_grid(self):
        prefs = self._prefs(applicant={"monthly_income": 2_500_000}, spouse={"monthly_income": 2_500_000})
        b = prefs.budget
        self.assertEqual(b.policy_income_annual, 60_000_000)
        self.assertEqual(b.policy_rate(200_000_000), 0.029)     # 4천~6천 구간, 보증금 1.5억 초과
        self.assertEqual(b.policy_rate(80_000_000), 0.027)
        b.policy_income_annual = 80_000_000
        self.assertIsNone(b.policy_rate(200_000_000))           # 7,500만 초과 → 버팀목 대상 아님


class TestConversion(unittest.TestCase):
    def _prefs(self):
        from rental_agent.models import Preferences
        prefs = Preferences(**yaml.safe_load((ROOT / "config" / "preferences.yaml").read_text(encoding="utf-8")))
        prefs.budget.resolve(Profile(cash_assets=150_000_000, monthly_net_income=5_000_000))
        return prefs

    def test_max_conversion_happy(self):
        from rental_agent.models import RentOption
        from rental_agent.scoring import convert_option, finance
        prefs = self._prefs()
        base = RentOption(deposit=114_000_000, monthly=430_000)          # SH 행복주택 39㎡ 평균
        c = convert_option(base, 0.5, 0.06, prefs)
        self.assertEqual(c.deposit, 114_000_000 + 43_000_000)           # 21.5만 × 12 ÷ 6% = 4,300만
        self.assertEqual(c.monthly, 215_000)
        fb, fc = finance(base, prefs), finance(c, prefs)
        self.assertLess(fc.burden, fb.burden)                            # 전환(6%) > 버팀목(3.2%) → 월 부담 감소

    def test_conversion_capped_by_financing(self):
        from rental_agent.models import RentOption
        from rental_agent.scoring import convert_option, max_financeable_deposit
        prefs = self._prefs()
        self.assertEqual(max_financeable_deposit(prefs), 125_000_000 + 250_000_000)
        big = RentOption(deposit=360_000_000, monthly=900_000)           # 규칙상 +9,000만 가능하나 자금 한도 3.75억
        c = convert_option(big, 0.5, 0.06, prefs)
        self.assertEqual(c.deposit, 375_000_000)
        self.assertIn("자금한도", c.label)

    def test_rule_parser(self):
        from rental_agent.extract import conversion_rule
        t = "○ 월임대료(▼) → 임대보증금(▲) 전환 : 월임대료의 50%까지 임대보증금으로 전환 가능하며, 전환 이율은 6%입니다."
        self.assertEqual(conversion_rule(t), {"max_ratio": 0.5, "rate": 0.06, "source": "공고문"})
        t2 = "- 월임대료를 임대보증금으로 전환 시: 월임대료의 60% 범위 이내에서 전환 가능\n· 전환이율: 연 6.7% (향후 변동 가능)"
        self.assertEqual(conversion_rule(t2)["max_ratio"], 0.6)
        self.assertAlmostEqual(conversion_rule(t2)["rate"], 0.067)


class TestLHTextTable(unittest.TestCase):
    SAMPLE = """(+)60,000 180,400 201,660 개별
신혼부부·
41 8 0 10 41.39 21.4787 19.906982.7756 120,400 6,020114,380 501,660 난방
한부모가족
(-)101,000 19,400 796,240
삼전 /
(+)54,000 174,400 181,500
청년
36B 7 0 10 36.33 29.8705 33.544199.7446 108,360 5,418102,942 406,350
천호 (소득有) /
(+)54,000 174,400 181,500
신혼부부·
120,400 6,020114,380 451,500 10~14
한부모가족"""

    def test_parse(self):
        from rental_agent.extract import units_from_lh_text
        us = units_from_lh_text(self.SAMPLE, "서울삼전,강동천호 행복주택 예비입주자 모집공고")
        self.assertEqual(len(us), 2)                         # 청년 행은 제외
        a, b = us
        self.assertEqual((a.complex_name, a.exclusive_area_m2, a.district), ("서울삼전", 41.39, "송파구"))
        self.assertEqual((a.options[0].deposit, a.options[0].monthly), (120_400_000, 501_660))
        self.assertEqual((a.options[1].deposit, a.options[1].monthly, a.options[1].converted), (180_400_000, 201_660, True))
        self.assertEqual((b.complex_name, b.unit_type, b.exclusive_area_m2), ("강동천호", "36B", 36.33))   # 형·면적 이월
        self.assertEqual(b.options[0].monthly, 451_500)


class TestPartialProfile(unittest.TestCase):
    def test_placeholder_inputs_are_unknown(self):
        p = Profile(cash_assets=150_000_000, monthly_net_income=5_000_000,
                    subscription=[{"holder": "applicant", "opened": None, "payments": None}])
        st, checks = evaluate(p, RULES["programs"]["happy"], RULES, date(2026, 11, 22))
        by = {c.item: c for c in checks}
        self.assertEqual(st, "UNKNOWN")
        self.assertEqual(by["청약통장"].status, "UNKNOWN")
        self.assertEqual(by["순위·가점(참고)"].status, "UNKNOWN")
        self.assertIn("입력 부족", by["순위·가점(참고)"].detail)


class TestProfileLoader(unittest.TestCase):
    def test_example_template_loads(self):
        from rental_agent.models import load_profile
        p = load_profile(yaml.safe_load((ROOT / "config" / "profile.example.yaml").read_text(encoding="utf-8")))
        self.assertIsNone(p.gross_monthly_income)
        self.assertEqual(p.ever_owned_home, False)          # last_home_sold: never

    def test_compact_mapping(self):
        from rental_agent.models import load_profile
        from rental_agent.eligibility import income_total, is_dual, _months_since_open
        d = {"household": {"marriage_date": "2023-05-10", "current_district": "성동구"},
             "income": {"gross_monthly": 5_500_000, "net_monthly": 5_000_000},
             "assets": {"cash": 150_000_000},
             "housing": {"homeless": True, "last_home_sold": "never"},
             "me": {"birth_date": "1994-03-01", "seoul_since": "2015-03-01",
                    "subscription": {"opened": None, "payments": 96}},
             "spouse": {"birth_date": "1995-05-01"}}
        p = load_profile(d)
        self.assertEqual(income_total(p), 5_500_000)
        self.assertIsNone(is_dual(p))                        # 미입력 → 외벌이 기준으로 판정
        self.assertEqual(p.total_assets, 150_000_000)        # total 비움 → cash
        self.assertEqual(p.owns_presale_right, False)
        self.assertEqual(str(p.homeless_since), "2023-05-10")  # 혼인일 < 만30세(2024-03-01)
        self.assertEqual(_months_since_open(p.subscription[0], date(2026, 11, 22)), 96.0)

    def test_legacy_flat_still_loads(self):
        from rental_agent.models import load_profile
        p = load_profile({"cash_assets": 150_000_000, "monthly_net_income": 5_000_000})
        self.assertEqual(p.cash_assets, 150_000_000)


class TestApplicantRole(unittest.TestCase):
    ON = date(2026, 11, 22)

    def _p(self, me: dict, spouse: dict, **hh):
        from rental_agent.models import load_profile
        d = {"household": {"marriage_date": "2024-10-12", "current_district": "성동구", **hh},
             "income": {"gross_monthly": 5_500_000, "net_monthly": 5_000_000, "dual_earner": True},
             "assets": {"cash": 150_000_000, "car_value": 0},
             "housing": {"homeless": True, "last_home_sold": "never"}, "me": me, "spouse": spouse}
        return load_profile(d)

    def _roles(self, p, prog, district=None):
        from rental_agent.eligibility import evaluate_roles
        return evaluate_roles(p, RULES["programs"][prog], RULES, self.ON, district=district)

    def test_swap_roles(self):
        from rental_agent.models import swap_roles
        p = self._p({"birth_date": "1987-03-01", "seoul_since": "2012-03-01", "district_since": "2021-06-01",
                     "subscription": {"opened": "2018-11-01", "payments": 96}},
                    {"birth_date": "1993-07-01", "seoul_since": "2019-09-01", "subscription": None})
        q = swap_roles(p)
        self.assertEqual(str(q.applicant.birth_date), "1993-07-01")
        self.assertEqual(q.applicant.name, "배우자")
        self.assertEqual(str(q.seoul_residence_since), "2019-09-01")
        self.assertEqual(str(q.spouse_district_residence_since), "2021-06-01")
        self.assertEqual([a.holder for a in q.subscription], ["spouse"])
        self.assertEqual(str(p.homeless_since), "2017-03-01")      # 나 만30세 < 혼인일
        self.assertEqual(str(q.homeless_since), "2023-07-01")      # 배우자 만30세 < 혼인일
        self.assertEqual(str(swap_roles(q).applicant.birth_date), "1987-03-01")

    def test_spouse_account_counts_only_for_spouse(self):
        me = {"birth_date": "1992-01-01", "seoul_since": "2015-01-01", "subscription": None}
        sp = {"birth_date": "1992-01-01", "seoul_since": "2015-01-01", "subscription": {"opened": "2019-01-01", "payments": 60}}
        st, checks, role, note = self._roles(self._p(me, sp), "national")
        self.assertEqual(role, "spouse")
        self.assertIn("청약", note)
        self.assertIn("신청자(배우자)", {c.item: c.detail for c in checks}["청약통장"])

    def test_age_limit_forces_younger_spouse(self):
        me = {"birth_date": "1985-01-01", "seoul_since": "2015-01-01", "subscription": {"opened": "2018-01-01", "payments": 96}}
        sp = {"birth_date": "1992-05-01", "seoul_since": "2020-03-01", "subscription": None}
        st, checks, role, note = self._roles(self._p(me, sp), "youth_safe_public")
        self.assertEqual(role, "spouse")
        self.assertNotEqual(st, "FAIL")
        self.assertTrue(note.startswith("배우자 명의로만 자격 충족"))
        st, _, role, _ = self._roles(self._p(me, sp), "long_jeonse")          # 장기전세는 본인 통장 1순위 → 나
        self.assertEqual(role, "me")

    def test_identical_and_household_only(self):
        same = {"birth_date": "1992-05-01", "seoul_since": "2015-03-01", "subscription": {"opened": "2018-01-01", "payments": 96}}
        p = self._p(dict(same), dict(same))
        self.assertEqual(self._roles(p, "youth_safe_public")[2], "either")
        role, note = self._roles(p, "integrated")[2:]
        self.assertEqual(role, "either")
        self.assertIn("개인 기준", note)

    def test_missing_spouse_inputs(self):
        role, note = self._roles(self._p({"birth_date": "1992-05-01", "subscription": {"payments": 96}}, {}), "national")[2:]
        self.assertEqual(role, "me")
        self.assertIn("미입력", note)

    def test_happy_accepts_either_spouse_account(self):
        p = self._p({"birth_date": "1992-05-01", "seoul_since": "2015-03-01", "subscription": None},
                    {"birth_date": "1993-05-01", "seoul_since": "2016-03-01", "subscription": {"opened": "2020-01-01", "payments": 30}})
        from rental_agent.eligibility import check_subscription
        self.assertEqual(check_subscription(p, RULES["programs"]["happy"], self.ON).status, "PASS")
        self.assertEqual(check_subscription(p, RULES["programs"]["national"], self.ON).status, "WARN")

    def test_mirinae_residence_applicant_payments_summed(self):
        p = self._p({"birth_date": "1990-01-01", "seoul_since": "2021-01-01", "subscription": {"opened": "2016-01-01", "payments": 80}},
                    {"birth_date": "1991-01-01", "seoul_since": "2010-01-01", "subscription": {"opened": "2022-01-01", "payments": 40}})
        st, checks, role, note = self._roles(p, "mirinae_apt")
        rp = {c.item: c.detail for c in checks}["순위·가점(참고)"]
        self.assertEqual(role, "spouse")                       # 서울 거주 16년 vs 5년
        self.assertIn("청약(부부합산)5", rp)                    # 80 + 40 = 120회
        self.assertIn("서울거주(신청자)5", rp)

    def test_lh_happy_has_no_points(self):
        from rental_agent.models import Notice, Preferences
        from rental_agent.pipeline import evaluate_notice, program_for
        n = Notice(uid="lh:1", source="seoul_housing_lh", operator="LH", title="행복주택 예비입주자", program="happy",
                   region="서울특별시", district="송파구")
        self.assertIsNone(program_for(n, RULES)["scheme"])
        p = self._p({"birth_date": "1990-01-01", "seoul_since": "2021-01-01", "subscription": {"opened": "2016-01-01", "payments": 80}},
                    {"birth_date": "1991-01-01", "seoul_since": "2010-01-01", "subscription": None})
        e = evaluate_notice(n, p, Preferences(), RULES, self.ON)
        self.assertEqual(e.applicant_role, "either")
        self.assertFalse(any(c.item.startswith("순위") for c in e.checks))

    def test_custom_local_points_and_tiebreak(self):
        me = {"birth_date": "1990-01-01", "district_since": "2023-01-01", "subscription": None}
        sp = {"birth_date": "1989-06-01", "district_since": "2023-01-01", "subscription": None}
        st, checks, role, note = self._roles(self._p(me, sp, current_district="강북구"), "custom_nw", district="강북구")
        rp = {c.item: c.detail for c in checks}["순위·가점(참고)"]
        self.assertIn("예상 1순위", rp)
        self.assertIn("강북구 거주2", rp)                       # 3.9년 → 3~5년 2점
        self.assertEqual(role, "spouse")                       # 동점 → 생년월일 빠른 순
        self.assertIn("동점", note)
        rp2 = self._roles(self._p(me, sp, current_district="성동구"), "custom_nw", district="강북구")[1]
        self.assertIn("예상 2순위", {c.item: c.detail for c in rp2}["순위·가점(참고)"])


class TestMergedRentCells(unittest.TestCase):
    def test_decimal_manwon_rent_and_merged_rows(self):
        from rental_agent.extract import units_from_rows
        rows = [  # 회기역 하트리움(2026-11-26) 공급표 구조: 월임대료 만원 소수, B2~B4 가격 셀 세로 병합(None)
            ["공급유형", None, "주거전용\n(타입)", "공급호수", "보증금 50%", None, "보증금70%", None],
            [None, None, None, None, "보증금", "임대료", "보증금", "임대료"],
            ["청년/\n신혼", "일반", "33.74㎡(B1)", "예비자", "12,300", "58.2", "17,200", "38.2"],
            [None, None, "33.82㎡(B2)", "예비자", None, None, None, None],
            ["합 계", None, None, "예비자", "", None, None, None],
        ]
        us = units_from_rows(rows, all_rows=False)
        self.assertEqual([u.exclusive_area_m2 for u in us], [33.74, 33.82])
        for u in us:
            self.assertEqual([(o.deposit, o.monthly) for o in u.options], [(123_000_000, 582_000), (172_000_000, 382_000)])


class TestSuperseded(unittest.TestCase):
    def test_correction_replaces_original(self):
        from rental_agent.models import Evaluation
        from rental_agent.pipeline import superseded
        a = Notice(uid="a", source="x", operator="LH", title="서울삼전 행복주택 예비입주자 모집공고")
        b = Notice(uid="b", source="x", operator="LH", title="[정정공고]서울삼전 행복주택 예비입주자 모집공고")
        ev = {k: Evaluation(uid=k, eligibility="PASS", checks=[], fit_score=80, components={}) for k in "ab"}
        superseded([a, b], ev)
        self.assertEqual(ev["a"].excluded_reason, "정정공고로 대체")
        self.assertIsNone(ev["b"].excluded_reason)


class TestSiteDistrict(unittest.TestCase):
    def test_notice_address_beats_site_category(self):
        from rental_agent.pipeline import site_gu
        n = Notice(uid="soco:1", source="soco", operator="민간", title="[민간임대] 연신내역 루미노816 추가모집공고", district="중랑구")
        site_gu(n, "- 주택위치 : 서울특별시 은평구 불광동 302-13번지 외 1필지 (3,6호선 연신내역 3번 출구)")
        self.assertEqual(n.district, "은평구")
        self.assertTrue(any("사이트 분류 중랑구" in x for x in n.notes))


class TestNotion(unittest.TestCase):
    MD = ("# 🏠 공공임대 브리핑 — 2026-11-29(일)\n\n> **추천 3건** · 마감 2건  \n> 가구 2인\n\n## 1. 추천\n\n"
          "| 점수 | 공고 | 월 부담 |\n|--:|---|--:|\n| 90 | [[정정공고]서울삼전 행복주택][L1] | **38만** |\n\n"
          "| 항목 | 내용 |\n|---|---|\n| 💸 월 부담 | **38만** = 월세 25만<br>관리비 별도 |\n\n"
          "- ✅ 대상: 혼인 2.1년\n일반 문단 [원문](<https://example.org/b>)\n\n[L1]: https://example.org/a\n")

    def test_page_id(self):
        from rental_agent.notion import page_id
        self.assertEqual(page_id("https://www.notion.so/me/공공임대-리포트-1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6?pvs=4"),
                         "1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6")
        self.assertEqual(page_id("1a2b3c4d-5e6f-47a8-b9c0-d1e2f3a4b5c6"), "1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6")
        self.assertEqual(page_id("https://www.notion.so/공공임대-리포트-1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6?v=9f8e7d6c5b4a39281706f5e4d3c2b1a0"),
                         "1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6")          # ?v= 보기 ID 무시
        self.assertEqual(page_id("https://www.notion.so/aaaabbbbccccddddeeeeffff00001111?p=1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6&pm=s"),
                         "1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6")          # 미리보기로 연 페이지

    def test_blocks(self):
        from rental_agent.notion import md_to_blocks
        b = md_to_blocks(self.MD)
        self.assertEqual([x["type"] for x in b], ["heading_1", "quote", "heading_2", "table", "table", "bulleted_list_item", "paragraph"])
        row = b[3]["table"]["children"][1]["table_row"]["cells"]
        link = [t for t in row[1] if t["text"].get("link")][0]
        self.assertEqual(link["text"]["content"], "[정정공고]서울삼전 행복주택")
        self.assertEqual(link["text"]["link"]["url"], "https://example.org/a")
        self.assertTrue(row[2][0]["annotations"]["bold"])
        self.assertEqual(b[3]["table"]["table_width"], 3)
        self.assertEqual(len(b[3]["table"]["children"]), 2)            # 구분선 행 제외
        cell = b[4]["table"]["children"][1]["table_row"]["cells"][1]
        self.assertIn("\n", "".join(t["text"]["content"] for t in cell))   # <br> → 줄바꿈
        self.assertEqual(b[6]["paragraph"]["rich_text"][1]["text"]["link"]["url"], "https://example.org/b")

    def test_limits_on_long_report(self):
        from rental_agent.notion import chunks, md_to_blocks
        md = "\n".join(f"- 항목 {i} " + "가" * 3000 for i in range(250))
        parts = chunks(md_to_blocks(md))
        self.assertTrue(all(len(p) <= 100 for p in parts))
        self.assertEqual(sum(len(p) for p in parts), 250)
        for p in parts:
            for blk in p:
                self.assertTrue(all(len(t["text"]["content"]) <= 2000 for t in blk["bulleted_list_item"]["rich_text"]))

    def test_publish_calls(self):
        import os
        from unittest import mock
        from rental_agent import notion
        calls = []

        class R:
            def __init__(self, js):
                self.status_code, self._js, self.headers, self.text = 200, js, {}, ""

            def json(self):
                return self._js

        def fake(method, url, timeout=None, json=None):
            calls.append((method, url.replace(notion.API, ""), json))
            return R({"id": "newpage", "url": "https://www.notion.so/newpage"})
        with mock.patch.dict(os.environ, {"NOTION_TOKEN": "x", "NOTION_PARENT_PAGE_ID": "1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6"}):
            nt = notion.Notion()
            nt.s.request = fake
            md = "\n".join(f"- {i}" for i in range(150))
            pid, url = nt.publish("공공임대 브리핑 2026-11-29", md, old_page="oldpage")
        self.assertEqual((pid, url), ("newpage", "https://www.notion.so/newpage"))
        self.assertEqual([(m, u) for m, u, _ in calls], [("PATCH", "/pages/oldpage"), ("POST", "/pages"), ("PATCH", "/blocks/newpage/children")])
        self.assertEqual(calls[1][2]["parent"], {"page_id": "1a2b3c4d5e6f47a8b9c0d1e2f3a4b5c6"})
        self.assertEqual(len(calls[1][2]["children"]) + len(calls[2][2]["children"]), 150)
