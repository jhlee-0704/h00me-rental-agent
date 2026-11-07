"""Title/policy → normalized program key, plus coarse district inference."""
from __future__ import annotations

import re

from .geo import districts_in_text
from .models import Notice

# order matters: first match wins
RULES: list[tuple[str, str, set[str]]] = [
    ("exclude_sale", r"공공분양|분양주택|이익공유형|분양전환\s*공고", set()),
    ("mirinae_apt", r"장기전세\s*주택?\s*(2|Ⅱ|II)\b|장기전세주택2|아파트형\s*미리내집|장기전세.*미리내집", {"P00036"}),
    ("mirinae_house", r"일반주택형\s*미리내집", set()),
    ("long_jeonse", r"장기전세", {"P00035"}),
    ("happy_nhtown", r"신혼희망타운\s*행복주택|행복주택\s*\(?신혼희망", {"P00059"}),
    ("happy", r"행복주택", {"P00032"}),
    ("national", r"국민임대|국임임대|국민공공임대", {"P00029"}),
    ("integrated", r"통합공공임대", set()),
    ("buy_nw2", r"신혼\W{0,2}신생아\s*매입\s*임대(주택)?\s*(Ⅱ|II|2)", {"P00041"}),
    ("buy_nw1", r"신혼\W{0,2}신생아\s*매입\s*임대(주택)?\s*(Ⅰ|I|1)?", {"P00040"}),
    ("jeonse_nw2", r"신혼\W{0,2}신생아\s*(Ⅱ|II|2)\s*전세임대|신혼\W{0,2}신생아\s*전세임대(주택)?\s*(Ⅱ|II|2)", {"P00046"}),
    ("jeonse_nw1", r"신혼\W{0,2}신생아.{0,6}전세임대", {"P00045"}),
    ("ddeun", r"든든\s*(전세|주택)", {"P00047"}),
    ("custom_nw", r"신혼부부\s*\(?수요자\s*맞춤|수요자\s*맞춤.*신혼", set()),
    ("long_safe_nw", r"장기안심.*신혼|미리내집\s*연계형", {"P00051"}),
    ("public_lease_10y", r"10년\s*공공임대|5년\s*공공임대|분납임대|6년\s*공공임대", set()),
    ("not_newlywed", r"청년\s*(매입|전세)|대학생|고령자|희망하우징|도전숙|공동생활가정|운영기관|기숙사|어린이집|집주인임대|"
                     r"주거급여|영구임대|다자녀\s*매입|재개발\s*임대|1인\s*창조|예술인|의료안심|지원주택|여성안심", set()),
    ("general_buy", r"매입\s*임대|일반\s*매입", {"P00038"}),
]
POLICY_TO_PROGRAM = {pid: key for key, _, pids in RULES for pid in pids}
POLICY_TO_PROGRAM.update({"P00054": "youth_safe_public", "P00055": "youth_safe_public"})


def classify(n: Notice) -> Notice:
    title = n.title
    if n.source == "soco":
        n.program = "youth_safe_public" if "공공" in (n.category or "") else "youth_safe_private"
    else:
        for pid in n.policy_ids:                       # site's own policy tag first
            if pid in POLICY_TO_PROGRAM:
                n.program = POLICY_TO_PROGRAM[pid]
                break
        if not n.program:
            for key, pat, _ in RULES:
                if re.search(pat, title):
                    n.program = key
                    break
        if not n.program:
            n.program = "unknown"
    # district (title-level; detail pages may refine later)
    if not n.district and n.region in (None, "서울특별시"):
        cands = districts_in_text(re.sub(r"\[[^\]]*지역본부\]", "", title))
        n.district_candidates = cands
        if len(cands) == 1:
            n.district = cands[0]
    if n.program in {"buy_nw1", "buy_nw2", "jeonse_nw1", "jeonse_nw2", "ddeun", "happy", "national",
                     "long_jeonse", "mirinae_apt", "mirinae_house", "youth_safe_public", "general_buy"} \
            and not n.district and re.search(r"\d{4}년|\d차|하반기|상반기|통합|모집공고", title):
        n.citywide = True
    return n
