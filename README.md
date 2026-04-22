# veilstream

**Streaming PII proxy for LLM chat.** Built on OpenAI's
[`privacy-filter`](https://huggingface.co/openai/privacy-filter) (Apache 2.0).

`veilstream` sits between your chat UI and the LLM. On the way out it detects
PII with Privacy Filter, mints realistic pseudonyms, and keeps a per-session
vault of the reverse mapping. On the way back it **streams the LLM's
response with pseudonyms swapped for real values as chunks arrive** — the
bit no other PII-for-LLM framework does. Pseudonyms that straddle chunk
boundaries are held in a buffer until the match is disambiguated; partial
prefixes never leak.

```python
from veilstream import PrivacyProxy

proxy = PrivacyProxy(detector="openai/privacy-filter", faker_seed=42)
session = proxy.session(session_id="conv_abc123")

safe_prompt = session.pseudonymize("Hi, I'm Jordan Reed (jordan@example.com).")
# safe_prompt == "Hi, I'm Allison Hill (donaldgarcia@example.net)."

messages = [*session.pseudonymized_history, {"role": "user", "content": safe_prompt}]
resp = await client.chat.completions.create(model="gpt-4o-mini", messages=messages)

final = session.deanonymize(resp.choices[0].message.content)
# final == "Hi, Jordan! I see your email jordan@example.com ..."

session.record_assistant_turn(resp.choices[0].message.content)
```

## What it's useful for

- **Chat UIs that can't send customer PII to a third-party LLM.** Your app
  still sees real names/emails/phones; the LLM only ever sees fakes. The
  user sees real values in the streamed response.
- **Audit + incident response.** `session.vault_snapshot()` gives you the
  full real↔pseudonym map, scoped to that conversation.
- **Per-tenant isolation.** The same real entity gets different pseudonyms
  across different `session_id`s. Cross-session leakage is structurally
  impossible.
- **Secrets discipline.** API keys and account numbers are redacted
  irreversibly — they cannot round-trip even if the LLM echoes the
  redaction placeholder.

## Install

```bash
pip install veilstream                 # core
pip install "veilstream[redis]"        # Redis-backed session store
pip install "veilstream[dev]"          # tests, hypothesis, mypy, ruff
```

Python ≥ 3.10. Core deps: `transformers`, `torch`, `faker`.

## Why it exists

Every existing PII-for-LLM framework falls short on streaming:

- **Microsoft Presidio** — batch only, no session concept.
- **LLM Guard** — `Vault` holds session state but `Deanonymize` needs the
  full LLM response before running.
- **LiteLLM's Presidio guardrail** — `output_parse_pii` fires after the
  whole response arrives. Users wait.
- **LangChain `PresidioReversibleAnonymizer`** — single-shot, built for RAG.

`veilstream` does streaming reversal with a trie + rolling-buffer algorithm
that's provably equivalent to batch replacement (see the property-based
test in `tests/test_stream.py`).

## Policy table

| Label              | Mode                              | Reversible |
| ------------------ | --------------------------------- | ---------- |
| `private_person`   | `faker.name()`                    | ✓          |
| `private_email`    | `faker.email()`                   | ✓          |
| `private_phone`    | `faker.phone_number()`            | ✓          |
| `private_address`  | coarse `City, ST`                 | ✓          |
| `private_url`      | stable hash alias                 | ✓          |
| `private_date`     | consistent session delta ±30 days | ✓          |
| `account_number`   | `[REDACTED_ACCOUNT]`              | ✗          |
| `secret`           | `[REDACTED_SECRET]`               | ✗          |

`Policy.default()` ships the above; `Policy.strict()` redacts everything
irreversibly; pass a custom `Policy` to the proxy for anything else.

## Streaming guarantees

The deanonymizer maintains a trie of the session's pseudonym → real map
and a *frontier* of active trie walks. A buffer position is **confirmed
safe to emit** only when every surviving walk is at a leaf node — no future
token could extend any pending match. Edge cases covered by the
property-based test suite (`tests/test_stream.py`):

- Pseudonym split across chunks.
- False-positive prefix (`Jordache` vs `Jordan`).
- Overlapping pseudonyms — longest match wins.
- Pseudonym at the very end of the stream with no trailing whitespace.
- Repeated pseudonyms in one response.
- Unicode and emoji inside pseudonyms.

The correctness invariant is exercised with
`@given` over random mappings and random chunk boundaries: for any text
and any chunking, the streaming output must match `substitute(text, trie)`.

## Latency

Measured against the real `openai/privacy-filter` checkpoint on an
Apple-silicon laptop (CPU inference — MPS is ~10× slower for this model):

| Per user turn              | Median (warm) | Cold start |
| -------------------------- | ------------- | ---------- |
| Short prompt (~60 B)       | **55 ms**     | 112 ms     |
| Medium prompt (~400 B)     | **150 ms**    | 485 ms     |
| Long prompt (~1.6 KB)      | **500 ms**    | 727 ms     |

| Per streaming chunk        | Overhead      |
| -------------------------- | ------------- |
| 1 B chunks                 | **0.001 ms**  |
| 64 B chunks                | **0.03 ms**   |
| Empty-vault 4 KB pass-through | 0.25 ms (total) |

You pay ~one Privacy Filter forward pass per user turn. Streaming reversal
is effectively free — orders of magnitude below typical LLM per-token
generation time.

Pass `device="cuda"` (if you have a GPU) for another 3-5× speedup on the
detector. On Apple silicon, stick with the default CPU — MPS regresses
this particular architecture.

## Session stores

```python
from veilstream import PrivacyProxy, InMemoryStore

PrivacyProxy(store=InMemoryStore())          # default, thread-safe dict
```

For multi-process deployments:

```python
import redis
from veilstream.stores.redis import RedisStore

PrivacyProxy(store=RedisStore(redis.from_url("redis://localhost")))
```

## Swapping the detector

`Detector` is a one-method protocol: `detect(text) -> list[Span]`. Plug in
anything — another HuggingFace model, Presidio, a regex, a remote API:

```python
class MyDetector:
    def detect(self, text):
        return [{"label": "private_person", "start": 0, "end": 3, "text": "..."}]

proxy = PrivacyProxy(detector=MyDetector(), policy=my_policy)
```

If you use a model with different labels, pair it with a `Policy` keyed
on that model's label vocabulary.

## Examples

- `examples/openai_proxy.py` — single-turn + streaming against OpenAI.
- `examples/anthropic_proxy.py` — Anthropic Messages with streaming.
- `examples/venice_demo.py` — end-to-end demo against Venice (OpenAI-compatible).
- `examples/fastapi_gateway.py` — drop-in OpenAI-compatible proxy server
  keyed by `X-Session-Id`.

## Scope

**In scope.** Privacy Filter as the default detector (pluggable), per-session
vault with bidirectional map, per-category operators, streaming-aware
deanonymization, multi-turn history that never re-runs the detector on
prior turns, pluggable session store.

**Out of scope.** General PII framework, shipping an LLM client, web
server, image/PDF support, compliance claims. This is a data-minimization
tool; it does not certify anonymization.

## Tests

```bash
pip install -e ".[dev]"
pytest                                                     # 63 unit tests
OPF_RUN_INTEGRATION=1 pytest tests/test_integration.py     # downloads the model
```

Covers the streaming deanonymizer (including 500+ Hypothesis-generated
chunkings), policy operators, vault round-tripping, multi-turn session
state, and end-to-end runs against the real Privacy Filter checkpoint.

## Caveats

- **Model quirks.** Privacy Filter's `aggregation_strategy="simple"` splits
  multi-token entities ("Jordan"/"Reed") and sometimes bleeds following
  tokens into email/URL spans (".com or"). `Session._apply_spans` trims
  edges and merges adjacent same-label spans, but accuracy is bounded by
  the detector.
- **Data minimization, not anonymization.** This library reduces
  exposure of obvious PII; it does not guarantee re-identification
  resistance against a motivated adversary with auxiliary information.
- **Reasoning LLMs.** Some providers (Qwen3, certain GLM variants) emit
  visible text via `reasoning_content` rather than `content`. Pull the
  right field before handing chunks to `deanonymize_stream`.

## License

Apache 2.0.
