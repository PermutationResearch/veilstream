# veilstream

**Streaming PII proxy for LLM chat, with provenance-anchored reversal.**
Apache 2.0. Python ≥ 3.10. Built on OpenAI's
[`privacy-filter`](https://huggingface.co/openai/privacy-filter) (pluggable).

veilstream sits between your chat UI and the LLM. On the way out it
detects PII, mints realistic pseudonyms, and keeps a per-session vault. On
the way back it **streams the LLM's response with pseudonyms reversed live
as chunks arrive** — tolerating pseudonyms that straddle chunk boundaries,
partial prefixes, and all the edge cases that trip up existing libraries.

It also introduces a **new algorithm — Provenance-Anchored Streaming
Pseudonymization (PASP)** — that closes the false-attribution attack every
prior library silently suffers from. See
[`docs/CORRECTNESS.md`](docs/CORRECTNESS.md) for the security reduction and
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) for empirical retention
numbers (100% exact retention on free-form tasks with the system-prompt
hint applied).

---

## The core problem

When an LLM streams its reply, you can't just run a regex-replace over the
final string — your user is staring at a half-rendered word. Existing
libraries (Presidio, LLM Guard, LiteLLM-Presidio, LangChain
`PresidioReversibleAnonymizer`) solve the batch case but punt on streaming
or do it naïvely.

They also all have a latent bug: **false attribution**. If the LLM
generates a name coincidentally matching one of your pseudonyms ("…for
instance, someone named Alice Smith would…"), they substitute the real
value in, mis-attributing the LLM's generic text to your real user. That's
a privacy failure inserted *by the gateway*.

## What veilstream contributes

1. **A correct streaming deanonymizer.** Trie + rolling buffer + a
   *frontier* of active trie walks. Provably equivalent to batch
   substitution for any chunking (see `docs/CORRECTNESS.md` §1). Verified
   with property-based testing over hundreds of Hypothesis-generated
   cases.

2. **PASP: cryptographically-anchored reversal.** Each reversible
   pseudonym goes out on the wire as `⟦a:p⟧` where `a` is a 4-char
   HMAC-derived anchor keyed on a per-session secret. The deanonymizer
   only reverses fully-anchored matches. An LLM cannot forge a valid
   anchor, so its coincidental productions of pseudonym strings stay as
   fake names — **the false-attribution attack is structurally
   impossible**. Probability of forgery is `~10⁻⁶` per inspection
   position under the HMAC-PRF assumption.

3. **Per-session multi-turn semantics.** Same real entity maps to same
   pseudonym within a session; prior turns are stored pseudonymized and
   never re-detected. The same entity across different sessions gets
   different pseudonyms (and different anchors).

4. **Pluggable everything.** `Detector`, `Policy`, operators, and
   `SessionStore` are all protocols. Swap Privacy Filter for Presidio, a
   regex, or a remote API in one line. Swap operators per category. Ship
   your own store.

## Quick start

```python
from veilstream import PrivacyProxy

proxy = PrivacyProxy(
    detector="openai/privacy-filter",
    faker_seed=42,
    anchored=True,  # enable PASP — recommended
)
session = proxy.session(session_id="conv_abc123")

safe_prompt = session.pseudonymize("Hi, I'm Jordan Reed (jordan@example.com).")
# safe_prompt == "Hi, I'm ⟦hla4:Allison Hill⟧ (⟦m3kt:donaldgarcia@example.net⟧)."

messages = [
    {"role": "system", "content": proxy.system_prompt_hint()},  # tells LLM to preserve markers
    *session.pseudonymized_history,
    {"role": "user", "content": safe_prompt},
]
resp = await client.chat.completions.create(model="gpt-4o-mini", messages=messages)
final = session.deanonymize(resp.choices[0].message.content)
# final restores real values for every properly-anchored mention;
# bare coincidental matches are left alone.
session.record_assistant_turn(resp.choices[0].message.content)
```

Streaming works the same way — call `session.deanonymize_stream(chunks)`
over the LLM's async iterable and yield the result to the user.

## Install

```bash
pip install veilstream                 # core
pip install "veilstream[redis]"        # Redis-backed session store
pip install "veilstream[dev]"          # tests, hypothesis, mypy, ruff
```

Core deps: `transformers`, `torch`, `faker`.

## What it's useful for

- **Chat UIs that can't send customer PII to a third-party LLM.** Your
  app still sees real names/emails/phones; the LLM only sees fakes; the
  user sees real values in the streamed response.
- **Audit + incident response.** `session.vault_snapshot()` gives you the
  full real↔pseudonym map, scoped to that conversation.
- **Per-tenant isolation.** The same real entity gets different
  pseudonyms across different `session_id`s. Cross-session leakage is
  structurally impossible.
- **Secrets discipline.** API keys and account numbers are redacted
  irreversibly — they cannot round-trip even if the LLM echoes the
  redaction placeholder.
- **Defense against LLM hallucination collisions.** With `anchored=True`,
  an LLM producing a pseudonym-shaped string by coincidence cannot cause
  your gateway to mis-attribute it to a real user.

## Policy table (defaults)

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

`Policy.default()` ships the above. `Policy.strict()` redacts everything
irreversibly. Pass a custom `Policy` to the proxy for anything else. In
anchored mode, irreversible categories are never wrapped — they cannot
be reversed even syntactically.

## Streaming guarantees

The deanonymizer maintains a trie of the session's pseudonym → real map
and a *frontier* of active trie walks. A buffer position is
**confirmed safe to emit** only when every surviving walk is at a leaf
node — no future token could extend any pending match.

Edge cases covered by [`tests/test_stream.py`](tests/test_stream.py):

- Pseudonym split across chunks.
- False-positive prefix (`Jordache` vs `Jordan`).
- Overlapping pseudonyms — longest match wins.
- Pseudonym at the very end of the stream with no trailing whitespace.
- Repeated pseudonyms in one response.
- Unicode and emoji inside pseudonyms.

Invariant — *"streaming output = batch output for any chunking"* — is
exercised with `@given` over random mappings and random chunk boundaries.

## PASP (anchored mode)

See [`docs/CORRECTNESS.md`](docs/CORRECTNESS.md) §2 for the security
reduction and [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) for the
full threat model.

**On the wire.** Each reversible pseudonym is wrapped as
`⟦{anchor}:{pseudonym}⟧` where `anchor = HMAC-SHA256(session_key,
pseudonym)[:4]` in lowercase base32. Irreversible categories
(`secret`, `account_number`) are never wrapped.

**On return.** The trie is keyed on the full `⟦anchor:pseudonym⟧`
string. An LLM cannot produce a valid anchor without the session key;
therefore its coincidental pseudonym mentions cannot be reversed.

**System prompt.** Use `proxy.system_prompt_hint()` in your LLM's
system message. Benchmark data shows LLMs paraphrase aggressively in
free-form tasks *without* this instruction (0% wrapper retention) but
preserve wrappers **100%** of the time *with* it. See
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) §3.

## Swapping the detector

`Detector` is a one-method protocol: `detect(text) -> list[Span]`.

```python
class MyDetector:
    def detect(self, text):
        return [{"label": "private_person", "start": 0, "end": 3, "text": "..."}]

proxy = PrivacyProxy(detector=MyDetector(), policy=my_policy)
```

If you use a detector with different labels, pair it with a `Policy`
keyed on that detector's label vocabulary.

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

## Examples

- [`examples/openai_proxy.py`](examples/openai_proxy.py) — single-turn + streaming against OpenAI.
- [`examples/anthropic_proxy.py`](examples/anthropic_proxy.py) — Anthropic Messages with streaming.
- [`examples/venice_demo.py`](examples/venice_demo.py) — end-to-end demo against Venice (OpenAI-compatible).
- [`examples/fastapi_gateway.py`](examples/fastapi_gateway.py) — drop-in
  OpenAI-compatible proxy server keyed by `X-Session-Id`.

## Benchmarks

Reproducible scripts:

- [`benchmarks/retention.py`](benchmarks/retention.py) — structured-task retention across wrapper formats and anchor lengths.
- [`benchmarks/retention_hard.py`](benchmarks/retention_hard.py) — free-form-task retention with/without the system prompt hint on one LLM.
- [`benchmarks/retention_multi_model.py`](benchmarks/retention_multi_model.py) — free-form retention across 7 Venice LLMs (4 non-reasoning + 3 reasoning), run in parallel.
- [`benchmarks/attack_frequency.py`](benchmarks/attack_frequency.py) — measures how often the false-attribution attack fires under a naive reverser, full-name pseudonyms.
- [`benchmarks/attack_frequency_firstname.py`](benchmarks/attack_frequency_firstname.py) — same, first-name-only pseudonyms (18% fire rate empirically).

Full results in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

**Headline numbers** (Venice AI, 7 models, 2026-04-22 — full tables in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)):

- **Streaming overhead:** <0.1 ms per chunk — invisible against LLM generation speed.
- **Detection overhead:** 55–500 ms per user turn, linear in input size, on CPU.
- **False-attribution attack fires 18% of the time** in first-name-pseudonym deployments under a naive (legacy) reverser — and 0% of the time under PASP.
- **PASP retention, free-form tasks, 7 models:** **68–100% with system prompt hint** (median 93%); 0–19% without. Reasoning models do not degrade retention.
- **Failure mode is safe.** When the wrapper is stripped, PASP declines to reverse — user sees the fake name, not a wrong real one.

## Scope

**In scope.** Privacy Filter as the default detector (pluggable),
per-session vault with bidirectional map, per-category operators,
streaming-aware deanonymization, multi-turn history that never
re-runs the detector on prior turns, pluggable session store,
provenance-anchored reversal.

**Out of scope.** General PII framework, shipping an LLM client, web
server, image/PDF support, compliance claims. This is a data-minimization
tool; it does not certify anonymization.

## Testing

```bash
pip install -e ".[dev]"
pytest                                                     # 80 unit tests
OPF_RUN_INTEGRATION=1 pytest tests/test_integration.py     # downloads the model
```

Coverage:
- `tests/test_stream.py` — streaming deanonymizer including 500+ Hypothesis cases.
- `tests/test_pasp.py` — anchor unforgeability, false-attribution attack blocked, session isolation.
- `tests/test_policy.py` — every operator.
- `tests/test_vault.py` — bidirectional mapping, normalization, session key.
- `tests/test_session.py` — multi-turn state, streaming orchestration.
- `tests/test_integration.py` — live end-to-end against the real Privacy Filter checkpoint.

## Documentation

- [`docs/CORRECTNESS.md`](docs/CORRECTNESS.md) — streaming equivalence proof + anchor unforgeability reduction.
- [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) — actors, attacks, residuals.
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — reproducible latency and retention measurements.

## License

Apache 2.0. See [`LICENSE`](LICENSE).
