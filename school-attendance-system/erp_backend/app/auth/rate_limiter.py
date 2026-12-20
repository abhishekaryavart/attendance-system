"""Bounded process-local authentication rate limiter without external dependencies."""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import OrderedDict, deque


def resolve_client_ip(remote_addr: str | None, x_forwarded_for: str | None, trusted_proxy_hops: int = 0) -> str:
    """Resolve client IP safely.

    Ignores X-Forwarded-For completely when `trusted_proxy_hops <= 0` so spoofed headers
    cannot bypass per-IP throttling. When running behind `N` trusted reverse proxies,
    extracts the `-(N)` hop from the right-hand side of X-Forwarded-For.
    """
    fallback = (remote_addr or "").strip() or "unknown"
    if trusted_proxy_hops <= 0 or not x_forwarded_for:
        return fallback

    parts = [p.strip() for p in x_forwarded_for.split(",") if p.strip()]
    if not parts:
        return fallback
    idx = len(parts) - trusted_proxy_hops
    if idx < 0:
        return parts[0]
    return parts[idx]


class BoundedAuthRateLimiter:
    """Thread-safe bounded in-memory sliding-window limiter for auth endpoints.

    Uses an OrderedDict LRU of at most `max_keys` deques to prevent unbounded memory
    growth under credential-stuffing or randomized-key abuse without requiring Redis.
    Note: Process-local state applies per WSGI worker; multi-worker production deployments
    should pair this with Nginx gateway-level `limit_req`.
    """

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        ip_max_requests: int = 20,
        account_max_requests: int = 8,
        max_keys: int = 4096,
    ) -> None:
        self._window = max(1, int(window_seconds))
        self._ip_max = max(1, int(ip_max_requests))
        self._acct_max = max(1, int(account_max_requests))
        self._max_keys = max(16, int(max_keys))
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def _consume(self, key: str, limit: int, now: float) -> tuple[bool, int]:
        cutoff = now - self._window
        dq = self._buckets.get(key)
        if dq is None:
            while len(self._buckets) >= self._max_keys:
                self._buckets.popitem(last=False)
            dq = deque()
            self._buckets[key] = dq
        else:
            self._buckets.move_to_end(key, last=True)

        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, math.ceil((dq[0] + self._window) - now))
            return False, retry_after

        dq.append(now)
        return True, 0

    def check_and_record(
        self,
        *,
        action: str,
        client_ip: str,
        identifier: str | None = None,
        now: float | None = None,
    ) -> tuple[bool, int]:
        """Record an auth attempt and return `(allowed, retry_after_seconds)`."""
        ts = time.monotonic() if now is None else now
        safe_ip = (client_ip or "unknown").strip()[:64]

        with self._lock:
            ip_ok, ip_retry = self._consume(f"{action}:ip:{safe_ip}", self._ip_max, ts)
            if not ip_ok:
                return False, ip_retry

            if identifier:
                # Keyed by (client_ip, sha256(identifier)) so unauthenticated traffic from
                # one IP cannot permanently lock out a legitimate account from another IP.
                id_digest = hashlib.sha256(identifier.strip().lower().encode("utf-8")).hexdigest()[:16]
                acct_ok, acct_retry = self._consume(f"{action}:ip_acct:{safe_ip}:{id_digest}", self._acct_max, ts)
                if not acct_ok:
                    return False, acct_retry

        return True, 0

    def clear(self) -> None:
        """Reset all in-memory buckets (for deterministic test isolation)."""
        with self._lock:
            self._buckets.clear()

    def tracked_bucket_count(self) -> int:
        with self._lock:
            return len(self._buckets)

