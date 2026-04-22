"""Top-level facade. Construct once; call ``.session(session_id=...)`` per conversation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Union

from .detector import Detector, HFDetector
from .policy import Policy
from .session import Session
from .stores.memory import InMemoryStore

if TYPE_CHECKING:
    from .stores.base import SessionStore


DetectorArg = Union[Detector, str, None]


class PrivacyProxy:
    """Owns the detector, policy, and session store. Mints ``Session`` objects."""

    def __init__(
        self,
        *,
        detector: DetectorArg = "openai/privacy-filter",
        policy: Policy | None = None,
        store: "SessionStore | None" = None,
        faker_seed: int | None = None,
        ttl_seconds: int = 60 * 60 * 24,
        max_buffer: int = 1024,
    ) -> None:
        self._detector: Detector
        if detector is None or isinstance(detector, str):
            model_name = detector or "openai/privacy-filter"
            self._detector = HFDetector(model=model_name)
        else:
            self._detector = detector
        self._policy = policy if policy is not None else Policy.default(faker_seed=faker_seed)
        self._store: SessionStore = store if store is not None else InMemoryStore()
        self._ttl = ttl_seconds
        self._max_buffer = max_buffer

    def session(self, *, session_id: str) -> Session:
        return Session(
            session_id=session_id,
            detector=self._detector,
            policy=self._policy,
            store=self._store,
            ttl_seconds=self._ttl,
            max_buffer=self._max_buffer,
        )

    @property
    def detector(self) -> Detector:
        return self._detector

    @property
    def policy(self) -> Policy:
        return self._policy


__all__ = ["PrivacyProxy"]
