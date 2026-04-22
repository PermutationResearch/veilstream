# Benchmarks

Reproducible scripts live in [`/benchmarks`](../benchmarks). All numbers
collected against Venice AI (`https://api.venice.ai/api/v1`) on 2026-04-22.

---

## 1. Latency (detector + pipeline)

Real `openai/privacy-filter` checkpoint on a 2024 Apple silicon laptop,
CPU inference.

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

**Device note.** MPS (Apple's Metal backend) is ~10× slower than CPU on
this model's MoE architecture. Stick with CPU on Apple silicon;
`device="cuda"` if you have a real GPU.

---

## 2. How often does the false-attribution attack actually fire?

Script: [`benchmarks/attack_frequency.py`](../benchmarks/attack_frequency.py)
(full-name Faker pseudonyms) and
[`benchmarks/attack_frequency_firstname.py`](../benchmarks/attack_frequency_firstname.py)
(first-name-only pseudonyms).

**Protocol.** Populate a vault with common Faker names. Send an LLM a
battery of generic creative-writing prompts (novel excerpts, testimonials,
diary entries, dialogue) with *no* PII in them. Count how many LLM
responses *would* trigger a false-attribution under a naive (unanchored)
reverser — i.e. contain a substring matching a vault pseudonym despite
the LLM never having seen or referenced our real user.

**Model:** `venice-uncensored`. 100 responses per configuration, 5 seeds.

| Pseudonym style        | Vault size | False-attribution fires | Rate |
| ---------------------- | ----------:| -----------------------:| ----:|
| Full Faker names (`name()`)       | 40 | 0 / 100  | **0.0%** |
| First names only (`first_name()`) | 60 | 18 / 100 | **18.0%** |

**Reading this.**

- **Full-name pseudonyms are naturally collision-resistant.** Full names
  like "Allison Hill" rarely appear in LLM-generated text coincidentally.
  In the vanilla veilstream configuration, naive reversal is accidentally
  safe.
- **First-name-only pseudonyms are badly exposed.** An 18% rate means
  roughly one in six responses in a first-name-pseudonym deployment would
  mis-attribute LLM-generated content to a real user. This is the
  deployment pattern PASP primarily defends against.
- **PASP makes the rate irrelevant.** Under anchored mode, reversal is
  cryptographically gated on a valid HMAC anchor; collision rate doesn't
  enter the security argument.

Examples of actual fires (first-name vault):

```
HIT names=['Sarah']    prompt="List three testimonials..."  resp="Here are three..."
HIT names=['Lisa']     prompt="Write a 2-sentence retelling..."  resp="Lisa leaned..."
HIT names=['Rachel']   prompt="Write a 3-sentence scene..."  resp="Rachel, the youngest..."
HIT names=['Emily']    prompt="Write a two-sentence dialogue..."  resp="...Emily stirred..."
HIT names=['Mark']     prompt="Write a 2-sentence retelling..."  resp="Julia was explaining to her friend Mark..."
```

---

## 3. PASP anchor retention — structured tasks

Script: [`benchmarks/retention.py`](../benchmarks/retention.py).
`venice-uncensored`, 270 calls (6 wrappers × 3 anchor lengths × 5
pseudonyms × 3 prompts).

Each prompt is a short explicit instruction ("echo this wrapped value").
Easy case — shows whether the LLM *can* preserve the marker when asked
plainly. The realistic case is §4.

**With system prompt hint:**

| Wrapper             | exact% | partial% | missing% | n  |
| ------------------- | ------:| --------:| --------:| --:|
| `⟦abcd:name⟧`       | **100.0** | 0.0 | 0.0 | 45 |
| `[[abcd:name]]`     | **100.0** | 0.0 | 0.0 | 45 |
| `{{abcd:name}}`     | **100.0** | 0.0 | 0.0 | 45 |
| `<<abcd:name>>`     | **100.0** | 0.0 | 0.0 | 45 |
| `\|abcd:name\|`     |  97.8 | 2.2 | 0.0 | 45 |
| ` ```abcd:name``` ` |  80.0 | 20.0 | 0.0 | 45 |

Anchor length (2/4/6 chars) made no meaningful difference. Triple-backtick
gets mangled because LLMs treat it as a Markdown code-block marker.

---

## 4. PASP retention — free-form tasks across 7 models

Script: [`benchmarks/retention_multi_model.py`](../benchmarks/retention_multi_model.py).
350 parallel calls (7 models × 25 free-form prompts × 2 conditions).

Scenarios: creative writing, indirect reference, summarization,
paraphrase, multi-turn follow-up — tasks where the LLM is strongly
tempted to paraphrase the entity (e.g. "Dear Allison," instead of
"Dear ⟦hla4:Allison Hill⟧,").

### Non-reasoning models

| Model                             | Passive exact% | With hint exact% |
| --------------------------------- | --------------:| ----------------:|
| `venice-uncensored`               | **0.0**  | **93.2** |
| `venice-uncensored-1-2`           | **0.0**  | **68.3** |
| `qwen3-next-80b`                  | 10.0 | **100.0** |
| `qwen3-235b-a22b-instruct-2507`   | 9.8  | **90.0**  |

### Reasoning models

| Model                     | Passive exact% | With hint exact% |
| ------------------------- | --------------:| ----------------:|
| `qwen3-5-9b`              | 12.5 | **100.0** |
| `qwen3-5-35b-a3b`         | 18.6 | **94.6**  |
| `zai-org-glm-4.7-flash`   | 14.7 | **78.8**  |

### Takeaways

- **Without the hint, passive retention is 0–19% across every model.**
  LLMs paraphrase aggressively in free-form tasks. Don't deploy PASP in
  anchored mode without `proxy.system_prompt_hint()`.
- **With the hint, retention is 68–100%.** Most models exceed 90%.
  Reasoning architectures do *not* degrade retention — they perform
  comparably to their non-reasoning siblings.
- **Model variance is real.** `venice-uncensored-1-2` and `zai-org-glm-4.7-flash`
  sit in the 68–79% band even with the hint. For production use, measure
  your chosen model before committing.
- **Failure mode is safe.** When the LLM strips the wrapper (bare mention
  or paraphrase), the deanonymizer declines to reverse. User sees the
  fake name — a soft UX failure, not a privacy leak. Security
  (no false attribution) is preserved in every case.

---

## 5. Utility ablation — does wrapping degrade LLM quality?

Script: [`benchmarks/utility.py`](../benchmarks/utility.py). 450 calls
across 6 frontier models, 5 tasks (formal email, haiku, dialogue,
recommendation letter, meeting-notes summary), 3 conditions:

- **A** — unwrapped, no system prompt (the quality ceiling)
- **B** — wrapped, no system prompt
- **C** — wrapped, with veilstream system prompt (the recommended PASP deployment)

Metrics per response: word count, entity-mention count, and a boolean
"confusion" flag (regex for `"brackets"`, `"marker"`, `"placeholder"`
etc. that indicate the LLM is treating the wrapper as the thing to
discuss instead of a marker to preserve).

### A (baseline) vs C (PASP recommended) deltas

| Model | Δ words | Δ mentions | Δ confusion % |
| --- | ---:| ---:| ---:|
| Claude Opus 4.7 | 0.0 | -0.12 | 0.0 |
| Claude Sonnet 4.6 | -3.0 | -0.16 | +4.0 |
| Llama 3.3 70B | -5.7 | -0.32 | 0.0 |
| GPT-4o | -3.4 | -0.08 | 0.0 |
| GPT-5.4 | -6.1 | -0.32 | 0.0 |
| Qwen 235B instruct | -3.8 | -0.08 | 0.0 |

**Reading this.** Every delta is within natural LLM-generation variance.
Median response loses 0–6 words out of 60–70, mention count is
essentially unchanged, confusion rate is zero across all models except
Claude Sonnet 4.6 where it ticks up by one response out of 25 (4%).

PASP wrapping is **utility-neutral** on these tasks. The security
guarantee is not paid for in response quality.

---

## 6. Putting it together — why PASP matters

Combining §2 and §4 gives the practical picture:

| Deployment regime                                  | Naive reverser | PASP (with hint) |
| -------------------------------------------------- | --------------:| ----------------:|
| Full-name pseudonyms, generic prompts              | 0% false-attribution | 0% false-attribution |
| **First-name pseudonyms, generic prompts**         | **18% false-attribution** | **0% false-attribution** |
| Free-form tasks, 7 models averaged                 | would reverse all bare mentions ambiguously | 89% mean retention of legitimate references |

The interesting case is first-name pseudonyms: the regime where PASP's
cryptographic guarantee converts a real 18%-of-responses vulnerability
into 0%. Full-name pseudonyms are accidentally safe under naive
reversal, but PASP makes safety explicit and portable across deployment
choices you might not have audited — you don't need to prove a low
collision rate; HMAC does it for you.

## Caveats

- All tests on Venice AI. Retention against OpenAI / Anthropic / local
  Llama-3 is untested — extending the matrix is the obvious next step.
- Temperature 0.3 for retention, 0.9 for attack-frequency (higher-temp
  generates more diverse names → higher collision).
- English-language prompts only. Non-Latin scripts may tokenize
  differently; retention could degrade.
- Attack frequency measured on one LLM's generation patterns; other
  LLMs may produce different collision rates.
