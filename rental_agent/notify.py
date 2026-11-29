"""Discord delivery: bot token (channel or DM) or webhook.

Env (.env):
  DISCORD_BOT_TOKEN + DISCORD_CHANNEL_ID      → 서버 채널로 전송
  DISCORD_BOT_TOKEN + DISCORD_USER_ID         → 봇이 DM 전송(봇과 같은 서버에 있어야 함)
  DISCORD_WEBHOOK_URL                          → 웹훅(봇 없이 채널 전송)
Limits enforced: content ≤ 2000, ≤ 10 embeds and ≤ 6000 embed chars per message,
title ≤ 256, description ≤ 4096, field value ≤ 1024. 429 → wait retry_after and retry.
"""
from __future__ import annotations

import json
import time
from datetime import date

import requests

from . import env
from .eligibility import household_size, income_base, income_ratio, income_total, is_dual
from .report import PROGRAM_KO, _best_opt, role_label, won

API = "https://discord.com/api/v10"
UA = "DiscordBot (https://github.com/jhlee-0704/h00me-rental-agent, 0.1)"
COLORS = {"PASS": 0x2ECC71, "WARN": 0xF1C40F, "UNKNOWN": 0x95A5A6, "FAIL": 0xE74C3C}


def _cut(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _embed_len(e: dict) -> int:
    n = len(e.get("title", "")) + len(e.get("description", "")) + len((e.get("footer") or {}).get("text", ""))
    return n + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", []))


WEEK = "월화수목금토일"
BADGE = {"PASS": "✅ 적합", "WARN": "⚠️ 경계", "UNKNOWN": "❔ 미확인", "FAIL": "❌ 부적합"}


def _md(d) -> str:
    return f"{d.month}/{d.day}({WEEK[d.weekday()]})"


def _dday(n, today) -> str:
    if not n.deadline:
        return n.status or "-"
    left = (n.deadline - today).days
    tag = "마감" if left < 0 else ("**오늘 마감**" if left == 0 else (f"**D-{left}**" if left <= 3 else f"D-{left}"))
    return f"{_md(n.deadline)} {tag}"


def _short(detail: str, n: int = 70) -> str:
    d = detail.split(" — ")[0]
    if "→" in d:
        d = d.split("→", 1)[1].strip()
    return _cut(d, n)


def role_short(e, profile=None) -> str | None:
    if not e.applicant_role:
        return None
    lab = role_label(e, profile)
    note = e.role_note or ""
    if e.applicant_role == "either":
        return "무관 — 누가 신청해도 같음"
    if "미입력 →" in note:
        other = (profile.spouse.name if profile else None) or "배우자"
        return f"**{lab}** — {other} 정보 미입력이라 비교 못 함"
    head, _, why = note.partition(" — ")
    return f"**{lab}** — " + _cut(why or head, 160)


def notice_embed(n, e, prefs, profile=None, today=None) -> dict:
    today = today or date.today()
    u = e.best_unit
    d = (u.district if u and u.district else None) or n.district or ("서울 전역" if n.citywide else "?")
    desc = [f"{PROGRAM_KO.get(n.program, n.program)} · **{d}**"]
    loc = []
    if u and u.walk_min_est is not None:
        loc.append(f"🚇 {u.nearest_station or '역'} 도보 {u.walk_min_est:.0f}분")
    if u and u.exclusive_area_m2:
        loc.append(f"📐 전용 {u.exclusive_area_m2:g}㎡" + (f" ({u.count}세대)" if u.count else ""))
    if loc:
        desc.append(" · ".join(loc))
    if u and (u.address or u.complex_name):
        desc.append(f"📍 {_cut((u.address or u.complex_name or '').strip(), 80)}")
    fields = [
        {"name": "점수", "value": f"**{e.fit_score:.0f}**/100", "inline": True},
        {"name": "자격", "value": BADGE[e.eligibility], "inline": True},
        {"name": "마감", "value": _cut(_dday(n, today), 1024), "inline": True},
    ]
    bo = _best_opt(u, prefs) if u else None
    if bo:
        conv = f"\n-# 월세→보증금 전환 적용 (원래 {won(bo.base_deposit)} / 월 {won(bo.base_monthly)})" if bo.converted else ""
        lab = f" · {bo.label}" if bo.label and not bo.converted else ""
        fields.append({"name": "💰 보증금 / 월세", "value": _cut(f"{won(bo.deposit)} / 월 {won(bo.monthly)}{lab}{conv}", 1024), "inline": False})
        if prefs.budget.equity is not None:
            from .scoring import finance
            f = finance(bo, prefs)
            if f.cost is None:
                v = f"❌ 자금 부족 (필요 대출 {won(f.loan)})"
            elif not f.loan:
                v = f"**{won(f.burden)}** (월세만, 대출 없음)"
            else:
                v = (f"**{won(f.burden)}** 이자만 · {won(f.burden_amortized)} {prefs.budget.repayment_years}년 원리금"
                     f"\n-# {f.product} 대출 {won(f.loan)} · 관리비 별도")
            fields.append({"name": "💸 월 부담 (월세+대출)", "value": _cut(v, 1024), "inline": False})
    rs = role_short(e, profile)
    if rs:
        fields.append({"name": "👤 신청 명의", "value": _cut(rs, 1024), "inline": False})
    todo = [f"• {c.item}: {_short(c.detail)}" for c in e.checks if c.status in ("FAIL", "WARN", "UNKNOWN")]
    todo += [f"• {x}" for x in e.flags if not x.startswith("마감 D-")]
    if todo:
        fields.append({"name": "⚠️ 확인할 점", "value": _cut("\n".join(todo[:6]), 1024), "inline": False})
    return {
        "title": _cut(n.title, 256),
        "url": n.url,
        "description": _cut("\n".join(desc), 4096),
        "color": COLORS.get(e.eligibility, 0x3498DB),
        "fields": fields[:25],
        "footer": {"text": _cut(f"운영 {n.operator} · 게시 {n.posted or '-'}", 2048)},
    }


def pack(embeds: list[dict]) -> list[list[dict]]:
    msgs, cur, size = [], [], 0
    for em in embeds:
        L = _embed_len(em)
        if cur and (len(cur) >= 10 or size + L > 5800):
            msgs.append(cur)
            cur, size = [], 0
        cur.append(em)
        size += L
    if cur:
        msgs.append(cur)
    return msgs


def build_payloads(res: dict, profile, prefs, rules: dict, report_md: str, min_score: float = 55,
                   notion_url: str | None = None, notion_err: str | None = None) -> list[dict]:
    today = res["today"]
    notices, evals = res["notices"], res["evals"]
    items = sorted(((notices[u], e) for u, e in evals.items()), key=lambda t: -t[1].fit_score)
    rec = [(n, e) for n, e in items if not e.excluded_reason and e.fit_score >= min_score and not (n.citywide and not n.units)]
    check = [(n, e) for n, e in items if not e.excluded_reason and n.citywide and not n.units]
    soon = [(n, e) for n, e in items if not e.excluded_reason and n.deadline and 0 <= (n.deadline - today).days <= 3]
    lines = [f"## 🏠 공공임대 브리핑 · {today.month}월 {today.day}일({WEEK[today.weekday()]})",
             f"**추천 {len(rec)}건** · 신규 {len(res['new'])} · 신혼부부 관련 진행중 {len(res['open'])}"]

    tot = income_total(profile)
    if tot is not None:
        n_ = household_size(profile)
        lines.append(f"소득 {won(tot)} = 기준({won(income_base(rules, n_))})의 {income_ratio(profile, rules):.0f}%"
                     + (" · 맞벌이" if is_dual(profile) else ""))
    if soon:
        lines += ["", "**⏰ 마감 임박**"] + [f"- [{_cut(n.title, 45)}](<{n.url}>) · {_dday(n, today)}" for n, _ in soon[:5]]
    if check:
        lines += ["", "**🔎 원문 확인 필요** (세대 표를 못 읽음)"] + [f"- [{_cut(n.title, 45)}](<{n.url}>)" for n, _ in check[:5]]
    roles: dict[str, set] = {}
    for n, e in rec + check:
        if e.applicant_role:
            roles.setdefault(PROGRAM_KO.get(n.program, n.program), set()).add(role_label(e, profile))
    if roles:
        lines += ["", "**👤 신청 명의**"] + [f"- {k}: {'/'.join(sorted(v))}" for k, v in roles.items()]
    if not rec:
        lines += ["", f"오늘은 추천 기준({min_score:.0f}점) 이상 공고가 없습니다."]
    bad = [k for k, v in res["sources"].items() if not str(v).startswith("OK")]
    if notion_err:
        bad.append(f"노션 발행({notion_err})")
    lines += ["", "-# " + ("수집 모두 정상" if not bad else "⚠️ 오류: " + ", ".join(bad)) + " · 전체 내용은 첨부 리포트"]
    payloads = [{"content": _cut("\n".join(lines), 2000), "embeds": [],
                 "file": (f"report-{today}.md", report_md.encode("utf-8"))}]
    for chunk in pack([notice_embed(n, e, prefs, profile, today) for n, e in rec[:20]]):
        payloads.append({"content": None, "embeds": chunk, "file": None})
    if notion_url:                       # 맨 마지막 메시지: 큰 제목 링크 + 카드
        payloads.append({"content": f"# 📒 [노션에서 오늘 리포트 열기](<{notion_url}>)",
                         "embeds": [{"title": f"공공임대 브리핑 {today} 전체 리포트 →", "url": notion_url,
                                     "description": f"추천 {len(rec)}건 · 공고별 조건 · 월 부담 · 자격 판정 · 신청 명의",
                                     "color": 0x2F80ED}],
                         "file": None})
    return payloads


class Discord:
    def __init__(self, timeout: float = 30.0):
        self.token = env.get("DISCORD_BOT_TOKEN")
        self.channel = env.get("DISCORD_CHANNEL_ID")
        self.user = env.get("DISCORD_USER_ID")
        self.webhook = env.get("DISCORD_WEBHOOK_URL")
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA

    def configured(self) -> bool:
        return bool(self.webhook or (self.token and (self.channel or self.user)))

    def _auth(self) -> dict:
        return {"Authorization": f"Bot {self.token}"}

    def _req(self, method: str, url: str, **kw) -> requests.Response:
        for _ in range(5):
            r = self.s.request(method, url, timeout=self.timeout, **kw)
            if r.status_code == 429:
                try:
                    wait = float(r.json().get("retry_after", 1.0))
                except Exception:
                    wait = 2.0
                time.sleep(min(wait, 30) + 0.2)
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"Discord {r.status_code}: {r.text[:300]}")
            return r
        raise RuntimeError("Discord rate limited (429) repeatedly")

    def _target(self) -> str:
        if self.webhook:
            return self.webhook + ("&" if "?" in self.webhook else "?") + "wait=true"
        ch = self.channel
        if not ch and self.user:
            ch = self._req("POST", f"{API}/users/@me/channels", headers=self._auth(),
                           json={"recipient_id": self.user}).json()["id"]
            self.channel = ch
        return f"{API}/channels/{ch}/messages"

    def send(self, payload: dict) -> None:
        url = self._target()
        headers = {} if self.webhook else self._auth()
        body = {k: v for k, v in (("content", payload.get("content")), ("embeds", payload.get("embeds") or None)) if v}
        body["allowed_mentions"] = {"parse": []}
        f = payload.get("file")
        if f:
            name, data = f
            body["attachments"] = [{"id": 0, "filename": name}]
            self._req("POST", url, headers=headers,
                      data={"payload_json": json.dumps(body, ensure_ascii=False)},
                      files={"files[0]": (name, data, "text/markdown")})
        else:
            self._req("POST", url, headers=headers, json=body)

    def send_all(self, payloads: list[dict]) -> int:
        for p in payloads:
            self.send(p)
            time.sleep(0.5)
        return len(payloads)

    def whoami(self) -> str:
        if self.webhook:
            r = self._req("GET", self.webhook)
            return f"webhook '{r.json().get('name')}' → channel {r.json().get('channel_id')}"
        r = self._req("GET", f"{API}/users/@me", headers=self._auth())
        return f"bot {r.json().get('username')} → " + (f"channel {self.channel}" if self.channel else f"DM user {self.user}")
