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
from .report import MARK, PROGRAM_KO, _best_opt, opt, role_label, role_text, won

API = "https://discord.com/api/v10"
UA = "DiscordBot (https://github.com/jhlee-0704/h00me-rental-agent, 0.1)"
COLORS = {"PASS": 0x2ECC71, "WARN": 0xF1C40F, "UNKNOWN": 0x95A5A6, "FAIL": 0xE74C3C}


def _cut(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _embed_len(e: dict) -> int:
    n = len(e.get("title", "")) + len(e.get("description", "")) + len((e.get("footer") or {}).get("text", ""))
    return n + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", []))


def notice_embed(n, e, prefs, profile=None) -> dict:
    u = e.best_unit
    d = (u.district if u and u.district else None) or n.district or ("서울 전역" if n.citywide else "?")
    dday = f" (D-{(n.deadline - date.today()).days})" if n.deadline and n.deadline >= date.today() else ""
    fields = [
        {"name": "점수", "value": f"{e.fit_score:.0f}", "inline": True},
        {"name": "자격", "value": MARK[e.eligibility], "inline": True},
        {"name": "마감/상태", "value": _cut(f"{n.deadline or n.status or '-'}{dday}", 1024), "inline": True},
    ]
    if e.role_note:
        fields.append({"name": "누구 명의로 신청", "value": _cut(role_text(e), 1024), "inline": False})
    if u:
        if u.walk_min_est is not None:
            fields.append({"name": "역·도보(추정)", "value": f"{u.nearest_station or ''} {u.walk_min_est:.0f}분", "inline": True})
        if u.exclusive_area_m2:
            fields.append({"name": "전용", "value": f"{u.exclusive_area_m2:g}㎡" + (f" ×{u.count}" if u.count else ""), "inline": True})
        bo = _best_opt(u, prefs)
        if bo:
            from .report import burden_text
            conv = f"\n(전환 전 {won(bo.base_deposit)} / 월 {won(bo.base_monthly)})" if bo.converted else ""
            fields.append({"name": "보증금/월세(월세 최소화)", "value": _cut(f"{won(bo.deposit)} / 월 {won(bo.monthly)}{conv}", 1024), "inline": False})
            if prefs.budget.equity is not None:
                fields.append({"name": "월 부담금액(월세+대출 납입)", "value": _cut(burden_text(bo, prefs) + f" · 관리비 별도", 1024), "inline": False})
        if u.complex_name or u.address:
            fields.append({"name": "단지", "value": _cut(f"{u.complex_name or ''} {u.address or ''}".strip(), 1024), "inline": False})
    key_checks = [c for c in e.checks if c.item in ("소득·자산", "순위·가점(참고)") or c.status in ("FAIL", "WARN")]
    if key_checks:
        fields.append({"name": "판정 근거", "value": _cut("\n".join(f"{c.item}: {c.detail}" for c in key_checks[:4]), 1024), "inline": False})
    if e.flags:
        fields.append({"name": "비고", "value": _cut(" / ".join(e.flags), 1024), "inline": False})
    return {
        "title": _cut(n.title, 256),
        "url": n.url,
        "description": _cut(f"{PROGRAM_KO.get(n.program, n.program)} · {d} · 운영 {n.operator}", 4096),
        "color": COLORS.get(e.eligibility, 0x3498DB),
        "fields": fields[:25],
        "footer": {"text": "public-rental-agent"},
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


def build_payloads(res: dict, profile, prefs, rules: dict, report_md: str, min_score: float = 55) -> list[dict]:
    today = res["today"]
    notices, evals = res["notices"], res["evals"]
    items = sorted(((notices[u], e) for u, e in evals.items()), key=lambda t: -t[1].fit_score)
    rec = [(n, e) for n, e in items if not e.excluded_reason and e.fit_score >= min_score and not (n.citywide and not n.units)]
    check = [(n, e) for n, e in items if not e.excluded_reason and n.citywide and not n.units]
    soon = [(n, e) for n, e in items if not e.excluded_reason and n.deadline and 0 <= (n.deadline - today).days <= 3]
    lines = [f"**공공임대 일일 리포트 — {today}**",
             "소스: " + " · ".join(f"{k} {v.split(' ')[0]}" for k, v in res["sources"].items()),
             f"신규 {len(res['new'])}건 · 신혼부부 관련 진행중 {len(res['open'])}건 · 추천 {len(rec)}건"]
    tot = income_total(profile)
    if tot is not None:
        n_ = household_size(profile)
        lines.append(f"가구 {n_}인 · 월 {won(tot)} = 기준소득({won(income_base(rules, n_))})의 {income_ratio(profile, rules):.0f}%"
                     + (" · 맞벌이" if is_dual(profile) else ""))
    if soon:
        lines.append("마감 임박: " + " / ".join(f"[{_cut(n.title, 40)}](<{n.url}>) D-{(n.deadline - today).days}" for n, _ in soon[:5]))
    if check:
        lines.append("원문 확인 필요: " + " / ".join(f"[{_cut(n.title, 40)}](<{n.url}>)" for n, _ in check[:5]))
    roles: dict[str, set] = {}
    for n, e in rec + check:
        if e.applicant_role:
            roles.setdefault(PROGRAM_KO.get(n.program, n.program), set()).add(role_label(e, profile))
    if roles:
        lines.append("신청 명의: " + " · ".join(f"{k} → {'/'.join(sorted(v))}" for k, v in roles.items()))
    if not rec:
        lines.append("오늘 추천 기준(55점) 이상 공고 없음. 전체 내용은 첨부 리포트 참고.")
    payloads = [{"content": _cut("\n".join(lines), 2000), "embeds": [],
                 "file": (f"report-{today}.md", report_md.encode("utf-8"))}]
    for chunk in pack([notice_embed(n, e, prefs, profile) for n, e in rec[:20]]):
        payloads.append({"content": None, "embeds": chunk, "file": None})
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
