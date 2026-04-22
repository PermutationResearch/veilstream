"""SessionStore protocol + in-memory reference implementation."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..vault import VaultState


@runtime_checkable
class SessionStore(Protocol):
    def get(self, session_id: str) -> VaultState | None: ...

    def put(self, session_id: str, state: VaultState, ttl_seconds: int) -> None: ...

    def delete(self, session_id: str) -> None: ...


__all__ = ["SessionStore"]
