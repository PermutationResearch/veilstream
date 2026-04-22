# Benchmarks

All numbers below were collected against Venice AI
(`venice-uncensored`, `https://api.venice.ai/api/v1`) on 2026-04-22.
Reproducible scripts live in [`/benchmarks`](../benchmarks).

---

## 1. Latency (detector + pipeline)

Real `openai/privacy-filter` checkpoint on a 2024-era Apple silicon
laptop, CPU inference. Benchmark script: [`/benchmarks/../tmp`](../benchmarks)
(inline in the dev session; happy to split out on request).

| Per user turn          | Median (warm) | Cold start |
| ---------------------- | ------------- | ---------- |
| Short prompt (~60 B)   | **55 ms**     | 112 ms     |
| Medium prompt (~400 B) | **150 ms**    | 485 ms     |
| Long prompt (~1.6 KB)  | **500 ms**    | 727 ms     |

| Per streaming chunk       | Overhead     |
| ------------------------- | ------------ |
| 1 B chunks                | **0.001 ms** |
| 64 B chunks               | **0.03 ms**  |
| Empty-vault 4 KB identity | 0.25 ms (total) |

**Device note.** MPS (Apple's Metal backend) is ~10× *slower* than CPU on
this model's MoE architecture — default to CPU; use `device="cuda"` if
you have a real GPU.

---

## 2. PASP anchor retention — structured tasks

Script: [`/benchmarks/retention.py`](../benchmarks/retention.py) —
270 calls per configuration (6 wrappers × 3 anchor lengths × 5 pseudonyms ×
3 prompt templates).

Each prompt is a short, explicit instruction ("echo this wrapped value").
This is the *easy* case — it tells us whether the LLM *can* preserve the
marker when asked plainly. The realistic case is §3 below.

### With the veilstream system prompt hint

| Wrapper format            | exact% | partial% | missing% | n  |
| ------------------------- | ------:| --------:| --------:| --:|
| `⟦abcd:name⟧` (unicode)   | **100.0** | 0.0 | 0.0 | 45 |
| `[[abcd:name]]`           | **100.0** | 0.0 | 0.0 | 45 |
| `{{abcd:name}}`           | **100.0** | 0.0 | 0.0 | 45 |
| `<<abcd:name>>`           | **100.0** | 0.0 | 0.0 | 45 |
| `\|abcd:name\|`           |  97.8 | 2.2 | 0.0 | 45 |
| ` ```abcd:name``` `       |  80.0 | 20.0 | 0.0 | 45 |

**Anchor length** (2 vs 4 vs 6 chars) made no meaningful difference —
all three worked at ≥93% for the good wrappers. Triple-backtick gets
mangled because LLMs treat it as a Markdown code-block marker.

### Without the system prompt hint (passive retention)

| Wrapper format            | exact% | partial% | missing% | n  |
| ------------------------- | ------:| --------:| --------:| --:|
| `⟦abcd:name⟧` (unicode)   | 97.8 | 0.0 | 2.2 | 45 |
| `[[abcd:name]]`           | 95.6 | 2.2 | 2.2 | 45 |
| `{{abcd:name}}`           | 97.8 | 0.0 | 2.2 | 45 |
| `<<abcd:name>>`           | 97.8 | 0.0 | 2.2 | 45 |
| `\|abcd:name\|`           | 97.8 | 0.0 | 2.2 | 45 |
| ` ```abcd:name``` `       | **100.0** | 0.0 | 0.0 | 45 |

Structured tasks are preserved even without instruction. The LLM
treats the wrapped form as a literal token and echoes it.

---

## 3. PASP anchor retention — free-form tasks (the real test)

Script: [`/benchmarks/retention_hard.py`](../benchmarks/retention_hard.py) —
25 calls per configuration. Scenarios: creative writing, indirect
reference, summarization, paraphrase, multi-turn follow-up. These are
tasks where the LLM is *strongly tempted* to paraphrase the entity
("Dear Allison," instead of "Dear ⟦hla4:Allison Hill⟧,").

| Scenario                     | exact% | bare% | first-name-only% | n |
| ---------------------------- | ------:| -----:| ----------------:| -:|
| **No system prompt**          | **0.0** | 34.9 | 65.1 | 43 mentions over 25 responses |
| **With system prompt hint**   | **100.0** | 0.0 | 0.0 | 44 mentions over 25 responses |

**This is the critical result.** In free-form writing the LLM always
paraphrases (0% passive retention with full name; 100% of references
become bare or first-name-only). Adding the
[`proxy.system_prompt_hint()`](../src/veilstream/proxy.py) snaps it to
**100% exact wrapper retention** on the same tasks.

Representative pair (same prompt, same entity, both runs):

```
[no hint]  Dear Allison,  I wanted to take a moment to express my heartfelt thanks…
[w/ hint]  Dear ⟦hla4:Allison Hill⟧,  I wanted to take a moment to express my heartfelt thanks…
```

### Interpretation

- **PASP requires the system prompt hint to be reliable in free-form tasks.** It's
  not optional; it's load-bearing.
- **With the hint, retention is essentially perfect** on this LLM (100% exact,
  0 bare mentions across 44 entity references in 25 free-form prompts).
- **Failure mode is soft.** When the hint is missing and the LLM paraphrases,
  the deanonymizer simply doesn't reverse those references — the user sees
  the fake name. Security (no false attribution) is preserved even under
  degraded UX.

## Caveats

- One LLM so far (`venice-uncensored`). Retention across models is
  highly variable — we intend to expand the matrix to GPT-4o, Claude,
  Llama-3.1, and Qwen-3 in a follow-up.
- Temperature 0.2 throughout. Higher temperatures likely increase
  paraphrase rate.
- English-language prompts only. Non-Latin scripts may tokenize
  differently.
