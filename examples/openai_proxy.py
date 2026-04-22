"""Minimal end-to-end usage against an OpenAI-compatible Chat Completions API.

Usage:

    pip install "veilstream" openai
    export OPENAI_API_KEY=...
    python examples/openai_proxy.py
"""

from __future__ import annotations

import asyncio
import os

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream import InMemoryStore, Policy, PrivacyProxy


async def main() -> None:
    client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])
    proxy = PrivacyProxy(
        detector="openai/privacy-filter",
        policy=Policy.default(faker_seed=42),
        store=InMemoryStore(),
    )
    session = proxy.session(session_id="demo-conv")

    user_message = (
        "Hi, I'm Jordan Reed (jordan@example.com). "
        "Remind me when my appointment on 2026-05-01 is."
    )

    safe_prompt = session.pseudonymize(user_message)
    messages = [
        *session.pseudonymized_history,
        {"role": "user", "content": safe_prompt},
    ]

    # Non-streaming call.
    resp = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages,
    )
    assistant_pseudo = resp.choices[0].message.content or ""
    print("== shown to user ==")
    print(session.deanonymize(assistant_pseudo))
    session.record_assistant_turn(assistant_pseudo)

    # Streaming call on a follow-up.
    safe_followup = session.pseudonymize("Thanks! Can you tell Jordan I'm on my way?")
    messages = [
        *session.pseudonymized_history,
        {"role": "user", "content": safe_followup},
    ]
    stream = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages,
        stream=True,
    )

    async def _text_chunks():  # type: ignore[no-untyped-def]
        async for event in stream:
            delta = event.choices[0].delta.content
            if delta:
                yield delta

    print("\n== streamed to user ==")
    async for chunk in session.deanonymize_stream(_text_chunks()):
        print(chunk, end="", flush=True)
    print()


if __name__ == "__main__":
    asyncio.run(main())
