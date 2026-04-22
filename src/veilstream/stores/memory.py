"""Thread-safe in-memory SessionStore. Default for single-process use."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from ..vault import VaultState


@dataclass(slots=True)
class _Entry:
    state: VaultState
    expires_at: float  # unix seconds; float('inf') means no expiry


class InMemoryStore:
    """Simple dict-backed store with monotonic expiry check.

    Expired entries are evicted on access — there's no background sweeper.
    """

    def __init__(self) -> None:
        self._data: dict[str, _Entry] = {}
        self._lock = threading.Lock()

    def get(self, session_id: str) -> VaultState | None:
        with self._lock:
            entry = self._data.get(session_id)
            if entry is None:
                return None
            if entry.expires_at < time.time():
                self._data.pop(session_id, None)
                return None
            return entry.state

    def put(self, session_id: str, state: VaultState, ttl_seconds: int) -> None:
        expires_at = time.time() + ttl_seconds if ttl_seconds > 0 else float("inf")
        with self._lock:
            self._data[session_id] = _Entry(state=state, expires_at=expires_at)

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._data.pop(session_id, None)


__all__ = ["InMemoryStore"]
