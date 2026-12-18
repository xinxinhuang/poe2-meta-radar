"""Small in-memory sliding-window limiter for the single-process web server."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping


class SlidingWindowLimiter:
    """Allow each key a fixed number of hits per rolling window.

    The web app runs as one process, so no cross-process storage is needed. Entries are
    pruned once their newest hit is older than the rule's window, and the total number
    of keys is bounded so a stream of different clients cannot grow memory forever.
    """

    def __init__(self, rules: Mapping[str, tuple[int, float]], *, max_keys: int = 8192,
                 clock: Callable[[], float] = time.monotonic):
        if not rules or max_keys < 1:
            raise ValueError("a limiter needs rules and room for at least one key")
        checked = {}
        for name, (limit, window) in rules.items():
            if not isinstance(limit, int) or limit < 1 or window <= 0:
                raise ValueError(f"{name!r} needs a positive whole limit and a positive window")
            checked[name] = (limit, float(window))
        self.rules = checked
        self.max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def hit(self, rule: str, key: str) -> tuple[bool, int]:
        """Count one hit. Returns (allowed, seconds until a slot opens when blocked)."""
        limit, window = self.rules[rule]
        now = self._clock()
        bucket_key = (rule, key)
        with self._lock:
            if bucket_key not in self._hits and len(self._hits) >= self.max_keys:
                self._prune(now)
                if len(self._hits) >= self.max_keys:
                    self._hits.pop(next(iter(self._hits)))
            hits = self._hits.setdefault(bucket_key, deque())
            cutoff = now - window
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return False, max(1, math.ceil(hits[0] + window - now))
            hits.append(now)
            return True, 0

    def _prune(self, now: float) -> None:
        for bucket_key, hits in list(self._hits.items()):
            window = self.rules[bucket_key[0]][1]
            if not hits or now - hits[-1] >= window:
                del self._hits[bucket_key]

    def clear(self) -> None:
        """Forget every counter. Used by tests and after an explicit operator reset."""
        with self._lock:
            self._hits.clear()
