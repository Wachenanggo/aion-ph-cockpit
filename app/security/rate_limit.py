"""In-process sliding-window rate limiting for this app's own endpoints.

This sits in front of the vendored library's own request budgets, which protect
GAC's gateway. These limits protect the app: sign-in attempts, SMS sends and
command bursts, per client IP, per phone number and per browser session.
"""
from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    limit: int
    window: float  # seconds


# bucket name -> rule
RULES: dict[str, Rule] = {
    "auth_start_ip": Rule(10, 15 * 60),
    "auth_start_phone": Rule(5, 60 * 60),
    "auth_captcha_session": Rule(15, 15 * 60),
    "auth_verify_ip": Rule(20, 60 * 60),
    "api_session": Rule(120, 60),
    # Same pace as the library's own budget towards GAC (6 commands a minute, 60 an hour), which
    # stays in force: a tighter limit here used to refuse Stop and Lock after ten presses.
    "command_session": Rule(60, 10 * 60),
}


class RateLimited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__("rate limited")
        self.retry_after = max(1, math.ceil(retry_after))


class RateLimiter:
    def __init__(self, rules: dict[str, Rule] | None = None, clock=time.monotonic) -> None:
        self._rules = dict(rules or RULES)
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()
        self._clock = clock

    @staticmethod
    def _key(value: str) -> str:
        # Never keep raw phone numbers or IPs as dictionary keys.
        return hashlib.sha256(value.encode()).hexdigest()[:32]

    def hit(self, bucket: str, value: str) -> None:
        """Record one attempt, or raise RateLimited without recording it."""
        rule = self._rules[bucket]
        now = self._clock()
        key = (bucket, self._key(value))
        with self._lock:
            stamps = self._hits.setdefault(key, deque())
            while stamps and stamps[0] <= now - rule.window:
                stamps.popleft()
            if len(stamps) >= rule.limit:
                raise RateLimited(stamps[0] + rule.window - now)
            stamps.append(now)
            if len(self._hits) > 50_000:
                self._prune(now)

    def _prune(self, now: float) -> None:
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= now - self._rules[k[0]].window]:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
