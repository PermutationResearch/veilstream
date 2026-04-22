# Examples

Runnable demos wiring veilstream up to different LLM providers and deployment
shapes. Each one uses anchored-mode PASP by default.

| File | What it shows |
| ---- | ------------- |
| [`openai_proxy.py`](openai_proxy.py) | Single-turn + streaming against OpenAI's Chat Completions API. |
| [`anthropic_proxy.py`](anthropic_proxy.py) | Streaming against Anthropic's Messages API. |
| [`venice_demo.py`](venice_demo.py) | End-to-end run against Venice AI (OpenAI-compatible proxy for Claude, GPT-5.4, Gemini, Grok, Llama, etc.). Doubles as an integration smoke test. |
| [`fastapi_gateway.py`](fastapi_gateway.py) | Drop-in OpenAI-compatible HTTP proxy. Point any client at it via `X-Session-Id` and PII is handled transparently. |

## Pattern

All examples follow the same three steps:

```python
safe_prompt = session.pseudonymize(user_msg)
messages = [
    {"role": "system", "content": proxy.system_prompt_hint()},
    *session.pseudonymized_history,
    {"role": "user", "content": safe_prompt},
]
# ... call LLM ...
async for chunk in session.deanonymize_stream(llm_chunks):
    yield chunk  # to user
```

The `system_prompt_hint()` call is important — without it, free-form LLM
tasks paraphrase entity names and strip PASP wrappers. See
[`../docs/BENCHMARKS.md`](../docs/BENCHMARKS.md) §4 for the empirical
numbers.
