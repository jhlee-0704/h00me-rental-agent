"""Polite HTTP client: honest User-Agent, per-host rate limit, bounded retries.

No header spoofing or bot-check evasion: if a site refuses this client
(geo-block, WAF), the caller records the source as unavailable.
"""
from __future__ import annotations

import time
import urllib.parse

import requests

USER_AGENT = "public-rental-agent/0.1 (personal notice monitor; +https://github.com/jhlee-0704/h00me-rental-agent)"
_MIN_INTERVAL_S = 1.0          # per host
_RETRY_STATUS = {429, 500, 502, 503, 504}


class SourceUnavailable(RuntimeError):
    """Raised when a host is unreachable or serves a block/placeholder page."""


class Http:
    def __init__(self, timeout: float = 30.0, retries: int = 3):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"})
        self.timeout = timeout
        self.retries = retries
        self._last: dict[str, float] = {}

    def _wait(self, url: str) -> None:
        host = urllib.parse.urlsplit(url).netloc
        dt = time.monotonic() - self._last.get(host, 0.0)
        if dt < _MIN_INTERVAL_S:
            time.sleep(_MIN_INTERVAL_S - dt)
        self._last[host] = time.monotonic()

    def request(self, method: str, url: str, **kw) -> requests.Response:
        kw.setdefault("timeout", self.timeout)
        err: Exception | None = None
        for attempt in range(self.retries + 1):
            self._wait(url)
            try:
                r = self.s.request(method, url, **kw)
                if r.status_code in _RETRY_STATUS and attempt < self.retries:
                    time.sleep(2 ** (attempt + 1))
                    continue
                r.raise_for_status()
                return r
            except (requests.ConnectionError, requests.Timeout) as e:  # transient
                err = e
                if attempt < self.retries:
                    time.sleep(2 ** (attempt + 1))
                    continue
            except requests.HTTPError as e:
                raise SourceUnavailable(f"{url}: HTTP {e.response.status_code}") from e
        raise SourceUnavailable(f"{url}: {err}")

    def get(self, url: str, **kw) -> requests.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> requests.Response:
        return self.request("POST", url, **kw)
