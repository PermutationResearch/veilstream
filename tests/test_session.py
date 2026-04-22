"""Session orchestration: multi-turn entity reuse, streaming integration,
and the "never re-detect" invariant."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest

from veilstream.detector import Span
from veilstream.policy import Policy
from veilstream.session import Session
from veilstream.stores.memory import InMemoryStore


@dataclass
class _FakeDetector:
    """Test detector driven by a static ``label, substring`` plan.

    Each ``detect`` scans the input for each configured ``(label, needle)``
    pair and emits spans for every non-overlapping occurrence. It also
    counts calls so tests can prove history isn't being re-run.
    """

    plan: list[tuple[str, str]]
    calls: list[str] = field(default_factory=list)

    def detect(self, text: str) -> list[Span]:
        self.calls.append(text)
        spans: list[Span] = []
        for label, needle in self.plan:
            start = 0
            while True:
                idx = text.find(needle, start)
                if idx == -1:
                    break
                spans.append(Span(label=label, start=idx, end=idx + len(needle), text=needle))
                start = idx + len(needle)
        return spans


def _fixed_policy(mapping: dict[str, str]) -> Policy:
    """Policy that substitutes each real value with a caller-supplied fake."""

    from veilstream.vault import VaultState

    class _StaticOp:
        reversible = True

        def apply(self, real: str, label: str, vault: VaultState) -> str:  # noqa: ARG002
            return mapping[real]

    return Policy(operators={}, default_operator=_StaticOp())


def _session(detector: _FakeDetector, mapping: dict[str, str]) -> Session:
    return Session(
        session_id="conv-1",
        detector=detector,
        policy=_fixed_policy(mapping),
        store=InMemoryStore(),
    )


def test_single_turn_pseudonymize_and_deanonymize() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})
    safe = s.pseudonymize("Hi, I'm Jordan.")
    assert safe == "Hi, I'm Alice."
    assert s.deanonymize("Tell Alice hi.") == "Tell Jordan hi."


def test_same_entity_across_turns_mints_once() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})

    # Turn 1
    safe1 = s.pseudonymize("Jordan is here.")
    assert safe1 == "Alice is here."
    s.record_assistant_turn("Hello, Alice!")

    # Turn 2 — entity reused. Vault should already contain the mapping.
    # Even if the "fake" policy is deterministic, the vault shortcircuits
    # the operator entirely the second time.
    safe2 = s.pseudonymize("Jordan is still here.")
    assert safe2 == "Alice is still here."
    s.record_assistant_turn("OK Alice.")

    # Entries were added once.
    reverse = s.vault_snapshot()
    jordan_entries = [e for e in reverse.values() if e["real"] == "Jordan"]
    assert len(jordan_entries) == 1


def test_never_redetects_prior_turns() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})

    s.pseudonymize("Jordan is here.")
    s.record_assistant_turn("Hi Alice!")
    s.pseudonymize("Jordan is back.")
    s.record_assistant_turn("Welcome Alice!")
    s.pseudonymize("Tell Jordan something.")
    s.record_assistant_turn("Told Alice.")

    # Exactly one detection per user turn. History is never rescanned.
    assert len(det.calls) == 3
    for call in det.calls:
        assert "Jordan" in call  # each is a user turn containing Jordan


def test_pseudonymized_history_contains_only_pseudonymized_content() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})

    s.pseudonymize("Hi Jordan")
    s.record_assistant_turn("Hello Alice")
    history = s.pseudonymized_history
    assert history == [
        {"role": "user", "content": "Hi Alice"},
        {"role": "assistant", "content": "Hello Alice"},
    ]
    assert "Jordan" not in history[0]["content"]


def test_clear_resets_session() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})
    s.pseudonymize("Hi Jordan")
    s.record_assistant_turn("Hello Alice")
    assert s.pseudonymized_history
    s.clear()
    assert s.pseudonymized_history == []
    assert s.vault_snapshot() == {}


# ---- streaming ----


async def _async_chunks(chunks: list[str]) -> AsyncIterator[str]:
    for c in chunks:
        yield c


@pytest.mark.asyncio
async def test_stream_deanonymize_restores_real_values_across_chunks() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan Reed")])
    s = _session(det, {"Jordan Reed": "Alice Smith"})

    # User sends real name; session pseudonymizes.
    safe = s.pseudonymize("Tell me about Jordan Reed.")
    assert safe == "Tell me about Alice Smith."

    # LLM streams a response that uses the pseudonym; we should see real names in the output.
    llm_chunks = ["Sure, ", "Alice Sm", "ith works at ", "Acme. Alice Smith is great."]
    out: list[str] = []
    async for chunk in s.deanonymize_stream(_async_chunks(llm_chunks)):
        out.append(chunk)
    full = "".join(out)
    assert full == "Sure, Jordan Reed works at Acme. Jordan Reed is great."


@pytest.mark.asyncio
async def test_stream_auto_records_assistant_turn_in_pseudonymized_form() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})

    s.pseudonymize("Tell me about Jordan.")
    chunks = ["Al", "ice is fine."]
    async for _ in s.deanonymize_stream(_async_chunks(chunks)):
        pass

    history = s.pseudonymized_history
    assert len(history) == 2
    assert history[-1] == {"role": "assistant", "content": "Alice is fine."}


@pytest.mark.asyncio
async def test_stream_pseudonym_split_across_chunks() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan Reed")])
    s = _session(det, {"Jordan Reed": "Alice Smith"})
    s.pseudonymize("About Jordan Reed.")

    # Pseudonym "Alice Smith" straddles chunk boundaries.
    chunks = ["Who is Al", "ice ", "Smit", "h?"]
    out: list[str] = []
    async for chunk in s.deanonymize_stream(_async_chunks(chunks)):
        out.append(chunk)
    assert "".join(out) == "Who is Jordan Reed?"


def test_pending_user_turn_only_commits_on_record() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _session(det, {"Jordan": "Alice"})
    s.pseudonymize("Hi Jordan")  # sets pending
    assert s.pseudonymized_history == []
    s.pseudonymize("Actually, Jordan again")  # overrides pending
    s.record_assistant_turn("Sure")
    history = s.pseudonymized_history
    assert len(history) == 2
    assert history[0]["content"] == "Actually, Alice again"


def test_store_persists_vault_across_session_instances() -> None:
    """Two Session objects with the same id share vault state via the store."""
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    store = InMemoryStore()
    policy = _fixed_policy({"Jordan": "Alice"})

    s1 = Session(session_id="abc", detector=det, policy=policy, store=store)
    s1.pseudonymize("Hi Jordan")
    s1.record_assistant_turn("Hello Alice")

    s2 = Session(session_id="abc", detector=det, policy=policy, store=store)
    # Entity should already be mapped in the vault loaded from the store.
    safe = s2.pseudonymize("Tell Jordan again")
    assert safe == "Tell Alice again"
