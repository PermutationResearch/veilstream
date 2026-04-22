"""Drop-in FastAPI gateway that proxies OpenAI-compatible chat completions
through a veilstream privacy session keyed by ``X-Session-Id``.

Run:

    pip install "veilstream" fastapi uvicorn openai
    export OPENAI_API_KEY=...
    uvicorn examples.fastapi_gateway:app --reload --port 8787

Then point your client at ``http://localhost:8787/v1/chat/completions``.
The gateway detects PII in the incoming request, forwards pseudonymized
messages to the upstream LLM, and streams the deanonymized response back
so callers see the original values.
"""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request  # type: ignore[import-not-found]
from fastapi.responses import StreamingResponse  # type: ignore[import-not-found]
from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream import InMemoryStore, Policy, PrivacyProxy

app = FastAPI()

_proxy = PrivacyProxy(
    detector="openai/privacy-filter",
    policy=Policy.default(faker_seed=int(os.environ.get("OPF_FAKER_SEED", "0"))),
    store=InMemoryStore(),
)
_client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])


@app.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    x_session_id: str | None = Header(default=None),
) -> Any:
    if not x_session_id:
        raise HTTPException(status_code=400, detail="X-Session-Id header is required")

    body = await request.json()
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise HTTPException(status_code=400, detail="messages[] is required")

    session = _proxy.session(session_id=x_session_id)
    # Pseudonymize only the latest user turn; prior turns are already in
    # pseudonymized form in session history.
    latest = messages[-1]
    safe_latest = {**latest, "content": session.pseudonymize(latest["content"])}
    upstream_messages = session.pseudonymized_history + [safe_latest]

    upstream_body = {**body, "messages": upstream_messages}
    stream = upstream_body.get("stream", False)

    if not stream:
        resp = await _client.chat.completions.create(**upstream_body)
        pseudo_reply = resp.choices[0].message.content or ""
        real_reply = session.deanonymize(pseudo_reply)
        session.record_assistant_turn(pseudo_reply)
        payload = resp.model_dump()
        payload["choices"][0]["message"]["content"] = real_reply
        return payload

    async def _gen():  # type: ignore[no-untyped-def]
        async def _chunks():  # type: ignore[no-untyped-def]
            async for event in await _client.chat.completions.create(**upstream_body):
                delta = event.choices[0].delta.content
                if delta:
                    yield delta

        async for chunk in session.deanonymize_stream(_chunks()):
            payload = {
                "choices": [{"delta": {"content": chunk}, "index": 0}],
                "object": "chat.completion.chunk",
            }
            yield f"data: {json.dumps(payload)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream")
