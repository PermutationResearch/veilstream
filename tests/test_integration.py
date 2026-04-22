"""Live integration test against the actual ``openai/privacy-filter`` checkpoint.

Gated behind ``OPF_RUN_INTEGRATION=1`` because it downloads multi-GB weights
on first run. Purpose: smoke-test the end-to-end flow against a handful of
hand-crafted prompts; not an accuracy benchmark.

Run with:

    OPF_RUN_INTEGRATION=1 pytest tests/test_integration.py -s
"""

from __future__ import annotations

import os

import pytest

from veilstream import InMemoryStore, Policy, PrivacyProxy

pytestmark = pytest.mark.skipif(
    os.environ.get("OPF_RUN_INTEGRATION") != "1",
    reason="Set OPF_RUN_INTEGRATION=1 to run (downloads model weights).",
)


def test_integration_simple_pii_roundtrip() -> None:
    proxy = PrivacyProxy(
        detector="openai/privacy-filter",
        policy=Policy.default(faker_seed=0),
        store=InMemoryStore(),
    )
    session = proxy.session(session_id="int-1")
    user = (
        "Hi, my name is Jordan Reed and my email is jordan@example.com. "
        "My card is 4111 1111 1111 1111."
    )
    safe = session.pseudonymize(user)
    # Nothing that looks like the originals should survive in the safe prompt.
    assert "Jordan Reed" not in safe
    assert "jordan@example.com" not in safe
    assert "4111 1111 1111 1111" not in safe
    snap = session.vault_snapshot()
    assert snap  # the detector emitted at least one reversible entry


def test_integration_secret_never_round_trips() -> None:
    proxy = PrivacyProxy(
        detector="openai/privacy-filter",
        policy=Policy.default(faker_seed=0),
        store=InMemoryStore(),
    )
    session = proxy.session(session_id="int-2")
    session.pseudonymize("My OpenAI API key is sk-proj-abcdef123456")
    # A pseudonymized reply from the LLM cannot leak the secret back, even if
    # it happens to mention the redacted placeholder.
    restored = session.deanonymize("I saw [REDACTED_SECRET] once.")
    assert "sk-proj-abcdef123456" not in restored
    assert "[REDACTED_SECRET]" in restored
