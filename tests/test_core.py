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
                                      checks=[CheckResult(item="소득·자산", status="PASS", detail="x" * 2000)], best_unit=u)
        return {"today": date(2026, 11, 7), "notices": notices, "evals": evals, "new": {"soco:0"}, "open": list(notices.values()),
                "sources": {"청년안심주택": "OK (13)"}, "mode": "kr"}

    def test_limits(self):
        from rental_agent.models import Preferences, Profile
        from rental_agent.notify import build_payloads, _embed_len
        payloads = build_payloads(self._res(), Profile(), Preferences(), RULES, "# report")
        self.assertLessEqual(len(payloads[0]["content"]), 2000)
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
