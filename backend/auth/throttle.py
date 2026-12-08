"""Failed-login throttle (M9).

Counts failed logins per account (email) and per client address inside a sliding window. Once an account has
LOGIN_MAX_FAILURES failures, or an address four times that, further attempts are refused with 429 until the oldest
failure leaves the window. A successful login clears the account's count. State is per process: with several API
processes each keeps its own count, so the effective limit is multiplied by the process count. A shared store
(database or cache) is the documented next step (docs/SECURITY_ASSESSMENT.md).
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

_lock = threading.Lock()
_fails: dict[str, deque] = defaultdict(deque)
IP_MULTIPLIER = 4


def _prune(q: deque, now: float, window: float) -> None:
    while q and now - q[0] > window:
        q.popleft()


def blocked(email: str, ip: str, settings, now: float | None = None) -> int:
    """Seconds until another attempt is allowed (0 = allowed)."""
    now = time.monotonic() if now is None else now
    window, limit = float(settings.LOGIN_FAILURE_WINDOW_SECONDS), settings.LOGIN_MAX_FAILURES
    wait = 0.0
    with _lock:
        for key, lim in ((f"a:{email.lower()}", limit), (f"i:{ip}", limit * IP_MULTIPLIER)):
            q = _fails[key]
            _prune(q, now, window)
            if len(q) >= lim:
                wait = max(wait, window - (now - q[0]))
    return int(wait) + 1 if wait > 0 else 0


def failed(email: str, ip: str, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _lock:
        _fails[f"a:{email.lower()}"].append(now)
        _fails[f"i:{ip}"].append(now)


def succeeded(email: str) -> None:
    with _lock:
        _fails.pop(f"a:{email.lower()}", None)


def reset() -> None:
    """Tests only."""
    with _lock:
        _fails.clear()
