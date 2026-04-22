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

## 4. PASP retention — 13 frontier LLMs

Script: [`benchmarks/retention_frontier.py`](../benchmarks/retention_frontier.py).
650 parallel calls (13 models × 25 free-form prompts × 2 conditions).
Per-call timeouts (60s non-reasoning, 120s reasoning). All calls
succeeded — **0 errors, 0 timeouts** across the run.

Scenarios: creative writing, indirect reference, summarization,
paraphrase, multi-turn follow-up. Tasks where the LLM is strongly
tempted to paraphrase the entity (e.g. "Dear Allison," instead of
"Dear ⟦hla4:Allison Hill⟧,").

### Results

| Family | Model | Passive | With hint |
| --- | --- | ---:| ---:|
| Anthropic | `claude-opus-4-7` | 11.1% | **100.0%** |
| Anthropic | `claude-sonnet-4-6` | 4.9% | **100.0%** |
| OpenAI | `gpt-5.4` (openai-gpt-54) | 25.0% | **100.0%** |
| OpenAI | `gpt-5.4-mini` | 20.0% | **100.0%** |
| OpenAI | `gpt-4o-2024-11-20` | 2.3% | **100.0%** |
| Google | `gemini-3-1-pro-preview` | 11.5% | 96.4% |
| Google | `gemini-3-flash-preview` | 10.7% | 92.3% |
| xAI | `grok-4-20` | 11.1% | **100.0%** |
| xAI | `grok-41-fast` | 13.6% | 95.1% |
| Meta | `llama-3.3-70b` | 0.0% | 74.6% |
| Alibaba | `qwen3-235b-a22b-instruct-2507` | 4.8% | 95.1% |
| Alibaba | `qwen3-235b-a22b-thinking-2507` *(reasoning)* | 17.1% | **100.0%** |
| Zhipu | `zai-org-glm-4.7` *(reasoning)* | 9.8% | **100.0%** |
| **Median** | | **11.1%** | **100.0%** |
| **Mean** | | **10.9%** | **96.4%** |

### Takeaways

- **Without the hint, passive retention is 0–25%.** LLMs paraphrase
  aggressively in free-form tasks. Don't deploy PASP in anchored mode
  without `proxy.system_prompt_hint()`.
- **With the hint, 8 of 13 models hit exactly 100%** (all Anthropic, all
  OpenAI, grok-4-20, qwen-thinking, glm-4.7). Four more sit at
  92–97%. Only Llama 3.3 70B underperforms at 74.6%.
- **Reasoning models preserve wrappers at least as well as
  non-reasoning.** `qwen3-235b-thinking` hits 100% (vs 95.1% for its
  instruct sibling); `glm-4.7` also reaches 100%. The thinking process
  doesn't strip markers.
- **Provider consistency.** Within Anthropic and OpenAI, every model
  tested hits 100%. Gemini lags by 4–8 points. Llama 3.3 70B at 74.6%
  is the outlier — likely a general instruction-following limitation
  of that model (its "bare" paraphrases account for ~15 of 59 mentions),
  not a PASP-specific issue.
- **Failure mode stays safe.** When a model strips the wrapper, the
  deanonymizer declines to reverse — user sees the fake name, not a
  mis-attributed real one. Security (no false attribution) holds at
  100% in every cell of the table.

### DeepSeek note

`deepseek-v3.2` via Venice's serverless endpoint was 3–5× slower than
the other models during our first run and was dropped from the default
matrix. Uncomment it in [`retention_frontier.py`](../benchmarks/retention_frontier.py)
to include.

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
