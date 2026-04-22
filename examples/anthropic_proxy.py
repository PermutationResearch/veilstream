"""Streaming usage against Anthropic's Messages API.

    pip install "veilstream" anthropic
    export ANTHROPIC_API_KEY=...
    python examples/anthropic_proxy.py
"""

from __future__ import annotations

import asyncio
import os

from anthropic import AsyncAnthropic  # type: ignore[import-not-found]

from veilstream import InMemoryStore, Policy, PrivacyProxy


async def main() -> None:
    client = AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    proxy = PrivacyProxy(
        detector="openai/privacy-filter",
        policy=Policy.default(faker_seed=42),
        store=InMemoryStore(),
    )
    session = proxy.session(session_id="anthropic-demo")

    user_message = "I'm Jordan Reed. Please email a summary to jordan@example.com."
    safe_prompt = session.pseudonymize(user_message)

    messages = [
        *session.pseudonymized_history,
        {"role": "user", "content": safe_prompt},
    ]

    async def _text_chunks():  # type: ignore[no-untyped-def]
        async with client.messages.stream(
            model="claude-opus-4-7",
            max_tokens=512,
            messages=messages,
        ) as stream:
            async for chunk in stream.text_stream:
                yield chunk

    async for chunk in session.deanonymize_stream(_text_chunks()):
        print(chunk, end="", flush=True)
    print()


if __name__ == "__main__":
    asyncio.run(main())
