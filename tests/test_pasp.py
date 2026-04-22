"""Provenance-Anchored Streaming Pseudonymization (PASP).

The key new property versus legacy (unanchored) behaviour:

**A pseudonym match that was not wrapped with a valid HMAC anchor at injection
time must not be reversed on the return path.**

This is what defends against the false-attribution attack — an LLM generating
text that happens to contain one of our pseudonym strings as a coincidence
(because Faker picked a name the LLM also knows). In unanchored mode that
coincidence silently becomes a wrong real value in the user's view; in
anchored mode it stays as a fake name, which is strictly better.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest

from veilstream.detector import Span
from veilstream.policy import Policy
from veilstream.session import Session
from veilstream.stores.memory import InMemoryStore
from veilstream.vault import (
    PASP_CLOSE,
    PASP_OPEN,
    VaultState,
    compute_anchor,
    wrap_pasp,
)


# ---- vault-level anchor primitives ----


def test_anchor_is_deterministic_per_key_and_pseudonym() -> None:
    key = b"x" * 32
    a1 = compute_anchor(key, "Alice")
    a2 = compute_anchor(key, "Alice")
    assert a1 == a2
    assert len(a1) == 4
    # Base32 lowercase character set.
    assert all(ch in "abcdefghijklmnopqrstuvwxyz234567" for ch in a1)


def test_anchor_differs_across_session_keys() -> None:
    a = compute_anchor(b"A" * 32, "Alice")
    b = compute_anchor(b"B" * 32, "Alice")
    assert a != b


def test_anchor_differs_across_pseudonyms_for_same_key() -> None:
    key = b"k" * 32
    assert compute_anchor(key, "Alice") != compute_anchor(key, "Bob")


def test_anchor_length_configurable() -> None:
    key = b"q" * 32
    assert len(compute_anchor(key, "Alice", length=2)) == 2
    assert len(compute_anchor(key, "Alice", length=8)) == 8


def test_vault_state_has_random_session_key_per_instance() -> None:
    v1 = VaultState("s1")
    v2 = VaultState("s2")
    assert v1.session_key != v2.session_key
    assert len(v1.session_key) == 32


def test_wrap_pasp_shape() -> None:
    wrapped = wrap_pasp("Alice", "abcd")
    assert wrapped.startswith(PASP_OPEN)
    assert wrapped.endswith(PASP_CLOSE)
    assert "abcd:Alice" in wrapped


def test_anchored_reverse_map_wraps_every_reversible_entry() -> None:
    v = VaultState("s1")
    v.remember("private_person", "Jordan", "Alice", reversible=True)
    v.remember("secret", "sk_live", "[REDACTED_SECRET]", reversible=False)
    rev = v.anchored_reverse_map()
    # Only the reversible entry should have a wrapped form pointing to Jordan.
    assert len(rev) == 1
    wrapped = next(iter(rev))
    assert rev[wrapped] == "Jordan"
    assert wrapped.startswith(PASP_OPEN)
    assert ":Alice" in wrapped


# ---- session-level PASP behaviour ----


@dataclass
class _FakeDetector:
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
                spans.append(
                    Span(label=label, start=idx, end=idx + len(needle), text=needle)
                )
                start = idx + len(needle)
        return spans


def _fixed_policy(mapping: dict[str, str]) -> Policy:
    class _StaticOp:
        reversible = True

        def apply(self, real: str, label: str, vault: VaultState) -> str:  # noqa: ARG002
            return mapping[real]

    return Policy(operators={}, default_operator=_StaticOp())


def _anchored_session(detector: _FakeDetector, mapping: dict[str, str]) -> Session:
    return Session(
        session_id="pasp",
        detector=detector,
        policy=_fixed_policy(mapping),
        store=InMemoryStore(),
        anchored=True,
    )


def test_anchored_pseudonymize_wraps_output() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    safe = s.pseudonymize("Hi, I'm Jordan.")
    # Pseudonym "Alice" must be wrapped; "Jordan" must be gone.
    assert "Jordan" not in safe
    assert PASP_OPEN in safe
    assert PASP_CLOSE in safe
    assert ":Alice" in safe


def test_anchored_roundtrip_reverses_wrapped_form() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    safe = s.pseudonymize("Hi, I'm Jordan.")
    # An honest LLM preserves the wrapper when echoing the pseudonym.
    llm_reply = f"Hello, {safe.split('Hi, ')[1].rstrip('.')}!"
    restored = s.deanonymize(llm_reply)
    assert "I'm Jordan" in restored
    assert PASP_OPEN not in restored


def test_anchored_blocks_false_attribution_attack() -> None:
    """The canonical attack: the LLM outputs a bare pseudonym string (either
    by echoing without the wrapper, or hallucinating it from its own training
    data) that happens to match a vault entry. In unanchored mode this wrongly
    becomes a real value in the user's view; in anchored mode it must not."""
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    s.pseudonymize("Hi, I'm Jordan.")

    # LLM output contains the bare pseudonym with no anchor around it —
    # simulating a coincidence or a marker-stripping LLM.
    unsafe_output = "For instance, someone named Alice might disagree."
    restored = s.deanonymize(unsafe_output)
    assert restored == unsafe_output  # Jordan must not appear
    assert "Jordan" not in restored


def test_anchored_blocks_wrong_anchor() -> None:
    """If the LLM (or an attacker) produces the wrapper shape with a wrong
    anchor, PASP must not reverse."""
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    s.pseudonymize("Hi, I'm Jordan.")

    forged = f"{PASP_OPEN}zzzz:Alice{PASP_CLOSE}"
    restored = s.deanonymize(f"Mentioning {forged} here.")
    assert "Jordan" not in restored
    assert forged in restored  # forgery passes through unchanged


def test_unanchored_mode_still_reverses_bare_pseudonym_legacy() -> None:
    """Regression: with anchored=False (default) the old behaviour holds —
    bare pseudonyms get reversed. PASP is opt-in."""
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = Session(
        session_id="legacy",
        detector=det,
        policy=_fixed_policy({"Jordan": "Alice"}),
        store=InMemoryStore(),
        anchored=False,
    )
    s.pseudonymize("Hi, I'm Jordan.")
    assert s.deanonymize("Someone named Alice left.") == "Someone named Jordan left."


def test_anchored_mode_preserves_same_entity_across_turns() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    turn1 = s.pseudonymize("Hi, I'm Jordan.")
    s.record_assistant_turn("Hi back.")
    turn2 = s.pseudonymize("Jordan again.")
    # Pseudonym and anchor must be stable across turns (same HMAC of same pseudo).
    assert _extract_anchor(turn1) == _extract_anchor(turn2)


def test_anchored_mode_different_sessions_get_different_anchors() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    store = InMemoryStore()
    sA = Session(
        session_id="A",
        detector=det,
        policy=_fixed_policy({"Jordan": "Alice"}),
        store=store,
        anchored=True,
    )
    sB = Session(
        session_id="B",
        detector=det,
        policy=_fixed_policy({"Jordan": "Alice"}),
        store=store,
        anchored=True,
    )
    pA = sA.pseudonymize("Hi, I'm Jordan.")
    pB = sB.pseudonymize("Hi, I'm Jordan.")
    # Same pseudonym, different sessions: anchors must differ.
    assert _extract_anchor(pA) != _extract_anchor(pB)


def test_secret_category_not_wrapped_in_anchored_mode() -> None:
    """Irreversible redactions (e.g. ``secret``) must NEVER be wrapped — even
    syntactically. Wrapping would let an attacker submit a forged anchor to
    get them reversed. Redactions are reversed by no one."""
    det = _FakeDetector(plan=[("secret", "sk_live_xyz")])

    class _Op:
        reversible = False

        def apply(self, real: str, label: str, vault: VaultState) -> str:  # noqa: ARG002
            return "[REDACTED_SECRET]"

    policy = Policy(operators={}, default_operator=_Op())
    s = Session(
        session_id="sec",
        detector=det,
        policy=policy,
        store=InMemoryStore(),
        anchored=True,
    )
    safe = s.pseudonymize("Key is sk_live_xyz.")
    assert "[REDACTED_SECRET]" in safe
    # The redaction must not be wrapped — it stays as a plain placeholder.
    assert f"{PASP_OPEN}" not in safe


# ---- robustness fixes (code-review-driven) ----


def test_clear_preserves_session_key_by_default() -> None:
    """``clear()`` must not rotate the session key silently — doing so would
    invalidate any wrapped tokens the gateway has already emitted and leave
    in-flight LLM responses unreversible."""
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    s.pseudonymize("Hi Jordan")
    k_before = s._vault.session_key  # noqa: SLF001
    s.clear()
    k_after = s._vault.session_key  # noqa: SLF001
    assert k_before == k_after


def test_vault_clear_rotate_key_opt_in() -> None:
    v = VaultState("s1")
    k1 = v.session_key
    v.clear()
    assert v.session_key == k1  # preserved by default
    v.clear(rotate_key=True)
    assert v.session_key != k1  # rotated on explicit request


def test_cached_irreversible_entry_stays_unanchored_on_reuse() -> None:
    """If an irreversible entry is cached in the vault, a later lookup via
    ``_pseudonym_for`` must render it WITHOUT a wrapper — even in anchored
    mode — preserving the "secrets never round-trip" guarantee.
    Regression test for the former hardcoded ``reversible=True`` on cache
    hits."""
    from veilstream.vault import VaultEntry

    det = _FakeDetector(plan=[("secret", "sk_live")])

    class _IrrOp:
        reversible = False

        def apply(self, real: str, label: str, vault: VaultState) -> str:  # noqa: ARG002
            return "[REDACTED_SECRET]"

    policy = Policy(operators={}, default_operator=_IrrOp())
    s = Session(
        session_id="irr",
        detector=det,
        policy=policy,
        store=InMemoryStore(),
        anchored=True,
    )
    # Pre-populate vault as if a prior turn had redacted the secret already.
    from veilstream.vault import normalize_key

    s._vault.real_to_entry[normalize_key("secret", "sk_live")] = VaultEntry(  # noqa: SLF001
        label="secret",
        real="sk_live",
        pseudonym="[REDACTED_SECRET]",
        reversible=False,
    )
    safe = s.pseudonymize("The key is sk_live.")
    assert "[REDACTED_SECRET]" in safe
    # Even though anchored=True, the redaction must not be wrapped.
    assert PASP_OPEN not in safe


@pytest.mark.asyncio
async def test_deanonymize_stream_records_turn_even_if_stream_errors() -> None:
    """If the LLM's async generator raises mid-stream, we still commit the
    assistant turn (with whatever was received) and clear pending_user —
    otherwise the next turn's history order gets corrupted."""
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    s.pseudonymize("Hi Jordan")

    class _Boom(Exception):
        pass

    async def flaky() -> AsyncIterator[str]:
        yield "partial output "
        raise _Boom("upstream died")

    with pytest.raises(_Boom):
        async for _ in s.deanonymize_stream(flaky()):
            pass
    # Assistant turn must have been committed despite the exception.
    hist = s.pseudonymized_history
    assert len(hist) == 2
    assert hist[0]["role"] == "user"
    assert hist[1]["role"] == "assistant"
    assert "partial output" in hist[1]["content"]


# ---- streaming PASP ----


async def _async_chunks(chunks: list[str]) -> AsyncIterator[str]:
    for c in chunks:
        yield c


@pytest.mark.asyncio
async def test_anchored_stream_reverses_only_wrapped_form() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    safe = s.pseudonymize("Hi, I'm Jordan.")
    wrapped_alice = _wrapped_substring(safe)

    # Mix: one honest wrapped reference + one hallucinated bare reference.
    chunks = [
        "The user ",
        wrapped_alice[:3],
        wrapped_alice[3:],
        " is here. Coincidentally a different Alice lives nearby.",
    ]
    out: list[str] = []
    async for c in s.deanonymize_stream(_async_chunks(chunks)):
        out.append(c)
    full = "".join(out)
    # Wrapped form reversed to Jordan; bare Alice left alone.
    assert "The user Jordan is here." in full
    assert "a different Alice lives nearby" in full


@pytest.mark.asyncio
async def test_anchored_stream_split_across_chunks() -> None:
    det = _FakeDetector(plan=[("private_person", "Jordan")])
    s = _anchored_session(det, {"Jordan": "Alice"})
    safe = s.pseudonymize("Hi, I'm Jordan.")
    wrapped = _wrapped_substring(safe)

    # Break the wrapper mid-bracket, mid-anchor, mid-pseudonym — all must
    # still resolve correctly.
    chunks = ["Said ", wrapped[:1], wrapped[1:3], wrapped[3:6], wrapped[6:], " earlier"]
    out: list[str] = []
    async for c in s.deanonymize_stream(_async_chunks(chunks)):
        out.append(c)
    assert "".join(out) == "Said Jordan earlier"


# ---- helpers ----


def _extract_anchor(wrapped_text: str) -> str:
    i = wrapped_text.index(PASP_OPEN)
    j = wrapped_text.index(":", i)
    return wrapped_text[i + 1 : j]


def _wrapped_substring(text: str) -> str:
    i = text.index(PASP_OPEN)
    j = text.index(PASP_CLOSE, i) + len(PASP_CLOSE)
    return text[i:j]
