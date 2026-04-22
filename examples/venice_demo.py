"""End-to-end demo against Venice AI (OpenAI-compatible).

Exercises both the single-shot and streaming paths, using a small substring
detector so we don't need the full privacy-filter checkpoint just to show
the plumbing works. Swap in ``HFDetector`` to test the real thing.

    export VENICE_API_KEY=...
    python examples/venice_demo.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass, field

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream import InMemoryStore, Policy, PrivacyProxy
from veilstream.detector import HFDetector, Span

VENICE_BASE_URL = "https://api.venice.ai/api/v1"
MODEL = os.environ.get("VENICE_MODEL", "venice-uncensored")


@dataclass
class SubstringDetector:
    """Stand-in for the real Privacy Filter model. Finds configured tokens only."""

    plan: list[tuple[str, str]] = field(default_factory=list)

    def detect(self, text: str) -> list[Span]:
        spans: list[Span] = []
        for label, needle in self.plan:
            start = 0
            while True:
                idx = text.find(needle, start)
                if idx == -1:
                    break
                spans.append(
                    Span(
                        label=label,
                        start=idx,
                        end=idx + len(needle),
                        text=needle,
                    )
                )
                start = idx + len(needle)
        return spans


async def run() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY to run this demo.", file=sys.stderr)
        sys.exit(1)

    use_real = os.environ.get("OPF_USE_REAL_DETECTOR", "1") == "1"
    detector: HFDetector | SubstringDetector
    if use_real:
        print("Loading openai/privacy-filter (first run downloads weights)...\n")
        detector = HFDetector(model="openai/privacy-filter")
    else:
        detector = SubstringDetector(
            plan=[
                ("private_person", "Jordan Reed"),
                ("private_email", "jordan@example.com"),
                ("private_phone", "415-555-0101"),
            ]
        )
    proxy = PrivacyProxy(
        detector=detector,
        policy=Policy.default(faker_seed=42),
        store=InMemoryStore(),
    )
    session = proxy.session(session_id="venice-demo")
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)

    user_message = (
        "Hi! I'm Jordan Reed. You can reach me at jordan@example.com or "
        "call 415-555-0101. Please write me a one-sentence welcome note "
        "that uses my name and mentions how to contact me."
    )
    print("USER (raw):", user_message, "\n")

    safe_prompt = session.pseudonymize(user_message)
    print("SAFE PROMPT (sent to Venice):", safe_prompt, "\n")
    print("VAULT AFTER PSEUDONYMIZE:")
    for key, entry in session.vault_snapshot().items():
        print(f"  {entry['label']:17}  {entry['real']!r}  ->  {entry['pseudonym']!r}")
    print()

    messages = [
        {"role": "system", "content": "Respond in one short sentence."},
        *session.pseudonymized_history,
        {"role": "user", "content": safe_prompt},
    ]

    # --- streaming path ---
    print("STREAMED TO USER (deanonymized live):")
    stream = await client.chat.completions.create(
        model=MODEL,
        messages=messages,
        stream=True,
        max_tokens=200,
        temperature=0.2,
    )

    async def _text_chunks():  # type: ignore[no-untyped-def]
        async for event in stream:
            choice = event.choices[0] if event.choices else None
            if not choice:
                continue
            delta = getattr(choice.delta, "content", None)
            if delta:
                yield delta

    raw_parts: list[str] = []

    async def _tee_raw(gen):  # type: ignore[no-untyped-def]
        async for c in gen:
            raw_parts.append(c)
            yield c

    async for chunk in session.deanonymize_stream(_tee_raw(_text_chunks())):
        print(chunk, end="", flush=True)
    print("\n")

    raw_reply = "".join(raw_parts)
    print("LLM RAW OUTPUT (pseudonymized, as Venice sent it):")
    print(raw_reply, "\n")

    # The streaming path records the assistant turn automatically.
    hist = session.pseudonymized_history
    print(f"HISTORY NOW HAS {len(hist)} TURNS")
    for i, m in enumerate(hist, 1):
        print(f"  {i}. [{m['role']}] {m['content'][:80]}{'...' if len(m['content']) > 80 else ''}")


if __name__ == "__main__":
    asyncio.run(run())
