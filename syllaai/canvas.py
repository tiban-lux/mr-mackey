"""Canvas REST client.

Lessons from the foundation (Canvas-Map):
- lists are paginated via the Link header -> always read all pages
- requests are metered (X-Rate-Limit-Remaining, starts at 700) -> slow down when low
- announcements default to the last few days -> callers pass start_date explicitly
"""
from __future__ import annotations

import time
from typing import Any

import requests


class CanvasError(RuntimeError):
    pass


class Canvas:
    def __init__(self, base_url: str, token: str, min_remaining: float = 150.0, pause: float = 0.0):
        self.base = base_url.rstrip("/") + "/api/v1/"
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"
        self.min_remaining = min_remaining
        self.pause = pause          # optional fixed pause between requests (first run)
        self.requests_made = 0

    def _throttle(self, r: requests.Response) -> None:
        self.requests_made += 1
        rem = r.headers.get("X-Rate-Limit-Remaining")
        if rem is not None and float(rem) < self.min_remaining:
            time.sleep(2.0)
        elif self.pause:
            time.sleep(self.pause)

    def _get(self, url: str, params: dict | None = None) -> requests.Response:
        full = url if url.startswith("http") else self.base + url.lstrip("/")
        for attempt in range(3):
            r = self.s.get(full, params=params, timeout=60)
            self._throttle(r)
            if r.status_code == 403 and "Rate Limit" in r.text:
                time.sleep(5 * (attempt + 1))
                continue
            return r
        return r

    def get(self, url: str, params: dict | None = None) -> Any:
        r = self._get(url, params)
        if r.status_code != 200:
            raise CanvasError(f"GET {url} -> {r.status_code}")
        return r.json()

    def get_all(self, url: str, params: dict | None = None) -> list | dict:
        """All pages of a list endpoint. Returns {'_status': code} on 401/403/404 instead of raising."""
        p = dict(params or {})
        p.setdefault("per_page", 100)
        r = self._get(url, p)
        out: list = []
        while True:
            if r.status_code != 200:
                return {"_status": r.status_code}
            j = r.json()
            if isinstance(j, dict):
                return j
            out += j
            nxt = r.links.get("next")
            if not nxt:
                return out
            r = self._get(nxt["url"])
