"""Redis-backed SessionStore. Requires the ``redis`` extra: ``pip install veilstream[redis]``.

Vault state is pickled — suitable for single-tenant deployments only. For
untrusted multi-tenant use, substitute a JSON serializer (and reconstruct
the ``operator_state`` sets / deltas explicitly).
"""

from __future__ import annotations

import pickle
from typing import Any

from ..vault import VaultState


class RedisStore:
    """Store vault state in Redis under a configurable key prefix."""

    def __init__(self, client: Any, *, prefix: str = "veilstream:") -> None:
        self._client = client
        self._prefix = prefix

    def _key(self, session_id: str) -> str:
        return f"{self._prefix}{session_id}"

    def get(self, session_id: str) -> VaultState | None:
        raw = self._client.get(self._key(session_id))
        if raw is None:
            return None
        return pickle.loads(raw)  # noqa: S301 - trusted single-tenant use only

    def put(self, session_id: str, state: VaultState, ttl_seconds: int) -> None:
        data = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
        if ttl_seconds > 0:
            self._client.set(self._key(session_id), data, ex=ttl_seconds)
        else:
            self._client.set(self._key(session_id), data)

    def delete(self, session_id: str) -> None:
        self._client.delete(self._key(session_id))


__all__ = ["RedisStore"]
