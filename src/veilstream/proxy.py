"""Top-level facade. Construct once; call ``.session(session_id=...)`` per conversation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Union

from .detector import Detector, HFDetector
from .policy import Policy
from .session import Session
from .stores.memory import InMemoryStore
from .vault import PASP_DEFAULT_ANCHOR_LEN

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
        anchored: bool = False,
        anchor_length: int = PASP_DEFAULT_ANCHOR_LEN,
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
        self._anchored = anchored
        self._anchor_length = anchor_length

    def session(self, *, session_id: str) -> Session:
        return Session(
            session_id=session_id,
            detector=self._detector,
            policy=self._policy,
            store=self._store,
            ttl_seconds=self._ttl,
            max_buffer=self._max_buffer,
            anchored=self._anchored,
            anchor_length=self._anchor_length,
        )

    def system_prompt_hint(self) -> str:
        """Instruction block to prepend to the LLM's system prompt when running
        in anchored mode. Tells the model to preserve ``⟦anchor:name⟧`` markers
        verbatim when it references those entities. Retention of the markers is
        what enables the strict-mode deanonymizer to reverse them safely."""
        if not self._anchored:
            return ""
        return (
            "Some names, emails, phone numbers, and other entities in the user's "
            "message appear wrapped in a privacy marker of the form "
            "⟦XXXX:value⟧ where XXXX is a short code. Preserve these markers "
            "exactly as-is whenever you refer to those entities in your response. "
            "Do not introduce new markers, do not strip or rewrite existing ones, "
            "and do not mention the markers themselves — just keep them wrapped "
            "around the same values."
        )

    @property
    def detector(self) -> Detector:
        return self._detector

    @property
    def policy(self) -> Policy:
        return self._policy


__all__ = ["PrivacyProxy"]
