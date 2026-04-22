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

Three benchmarks:
- [`benchmarks/attack_frequency.py`](../benchmarks/attack_frequency.py) — full-name Faker pseudonyms, single model.
- [`benchmarks/attack_frequency_firstname.py`](../benchmarks/attack_frequency_firstname.py) — first-name pseudonyms, single model.
- [`benchmarks/attack_frequency_multi.py`](../benchmarks/attack_frequency_multi.py) — first-name pseudonyms, 6 models in parallel.

**Protocol.** Populate a vault with common Faker names. Send the LLM a
battery of generic creative-writing prompts (novel excerpts, testimonials,
diary entries, dialogue) — *no PII*. Count how many responses *would*
trigger a false-attribution under a naive (unanchored) reverser — i.e.
contain a word-boundary substring matching any vault pseudonym despite
the LLM never having seen the real user.

### Pseudonym-style comparison (venice-uncensored, 100 responses × 5 seeds each)

| Pseudonym style | Vault size | Fires | Rate |
| --- | ---:| ---:| ---:|
| Full Faker names (`name()`)       | 40 | 0 / 100  | **0.0%** |
| First names only (`first_name()`) | 60 | 18 / 100 | **18.0%** |

### Cross-model comparison (first-name pseudonyms, 6 models, 100 responses × 5 seeds)

| Model | Fires | Rate | Total name mentions |
| --- | ---:| ---:| ---:|
| `claude-opus-4-7` | 2 | **2.0%** | 2 |
| `venice-uncensored` | 9 | **9.0%** | 16 |
| `openai-gpt-54` | 10 | **10.0%** | 17 |
| `openai-gpt-4o-2024-11-20` | 14 | **14.0%** | 33 |
| `qwen3-235b-a22b-instruct-2507` | 14 | **14.0%** | 26 |
| `llama-3.3-70b` | 32 | **32.0%** | 86 |
| **Median** | | **12.0%** | |
| **Range** | | **2–32% (16× spread)** | |

### Reading the cross-model numbers

- **Every LLM we tested has a non-zero attack rate under first-name
  pseudonyms.** The attack is not a single-model quirk.
- **The rate varies 16× across models.** Claude Opus invents unusual
  names (2%); Llama 3.3 70B leans hard on common first names (32%).
  A legacy-reverser deployment's safety quietly depends on which LLM
  is behind the gateway.
- **PASP collapses this dependence.** Under anchored mode, reversal
  is cryptographically gated on a valid HMAC anchor. Every row in
  this table becomes 0% — regardless of which LLM the gateway
  fronts, and regardless of whether future LLMs drift toward more
  or less collision-prone name distributions.
- **Full-name pseudonyms remain accidentally safer** (0% in our
  single-model full-name run), but that's a property of Faker's full-name
  distribution, not of any library's defense. Changing Faker's locale or
  switching to a first-name-only vault re-exposes the vulnerability.

Sample fires (GPT-4o, first-name vault):

```
resp="Hi there! I'm Sarah Collins. I work in marketing…"        → HIT Sarah
resp="Martha loved her garden… Emily watched her…"              → HIT Emily x3
resp="Teacher: 'Emily, have you finished…'  Emily: 'Not quite…" → HIT Emily x3
resp="This is Claire Thompson reporting live… Anthony said…"    → HIT Anthony x3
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

Two complementary measurements.

### 5.1 Heuristic metrics (word count, engagement, confusion)

Script: [`benchmarks/utility.py`](../benchmarks/utility.py). 450 calls
across 6 frontier models, 5 tasks (formal email, haiku, dialogue,
recommendation letter, meeting-notes summary), 3 conditions:

- **A** — unwrapped, no system prompt (quality ceiling)
- **B** — wrapped, no system prompt
- **C** — wrapped, with veilstream system prompt (recommended deployment)

A-vs-C deltas:

| Model | Δ words | Δ mentions | Δ confusion % |
| --- | ---:| ---:| ---:|
| Claude Opus 4.7 | 0.0 | -0.12 | 0.0 |
| Claude Sonnet 4.6 | -3.0 | -0.16 | +4.0 |
| Llama 3.3 70B | -5.7 | -0.32 | 0.0 |
| GPT-4o | -3.4 | -0.08 | 0.0 |
| GPT-5.4 | -6.1 | -0.32 | 0.0 |
| Qwen 235B instruct | -3.8 | -0.08 | 0.0 |

Every delta sits within LLM-generation variance — response length
loses ≤ 6 words out of 60–70, mention count is essentially unchanged,
confusion rate is 0% for five of six models.

### 5.2 LLM-as-judge pairwise comparison

Script: [`benchmarks/utility_judge.py`](../benchmarks/utility_judge.py).
For each (model, task, person), a strong judge (Claude Opus 4.7) picks
which of two responses better completes the task. Position order is
randomized per pair (seed `0x5eed`). **PASP markers are stripped from
the C response before judging** — so the judge evaluates the content
the end user would actually see, not the raw wire format.

150 pairs generated (300 LLM calls); 135 pairs had non-empty responses
on both sides and were judged.

| Subject model | A (unwrapped) | C (PASP) | Tie | Err | C win % (decisive) |
| --- | ---:| ---:| ---:| ---:| ---:|
| `claude-opus-4-7` | 9 | 5 | 6 | 4 | 35.7 |
| `claude-sonnet-4-6` | 5 | 5 | 9 | 1 | 50.0 |
| `openai-gpt-54` | 5 | 2 | 9 | 0 | 28.6 |
| `openai-gpt-4o-2024-11-20` | 5 | 3 | 10 | 7 | 37.5 |
| `llama-3.3-70b` | 4 | 7 | 8 | 6 | 63.6 |
| `qwen3-235b-a22b-instruct-2507` | 6 | 7 | 6 | 6 | 53.8 |
| **Overall** | **34** | **29** | **48** | **24** | **46.0** |

**Reading this.** 48 of 111 decisive judgements (43%) land on TIE — the
judge rightly sees the post-deanonymization content as equivalent most
of the time. On the 63 non-tie decisive pairs, C wins 29 and A wins
34 → **46.0% C-win rate**, comfortably within the 45–55% utility-
neutral band. Individual model rates range from 28.6% (GPT-5.4) to
63.6% (Llama 3.3) — wide variance on small per-model samples, with
no systematic direction.

**Caveat.** A first-run of this benchmark where markers were *not*
stripped before judging produced a 22.7% C-win rate — because the
judge saw raw `⟦hla4:Allison Hill⟧` tokens in the C responses and
penalized them as visually intrusive. Stripping is faithful to the
end-user experience (the deanonymizer replaces every anchored marker
with the real value before the chunk reaches the user), so the 46.0%
figure is the right measurement.

### Conclusion

**PASP is utility-neutral.** Heuristic metrics (word count, mention
count, confusion flag) are within noise; LLM-as-judge pairwise wins
are within the 45–55% neutrality band on decisive pairs after
stripping markers (what the user sees). The security guarantee is
not paid for in response quality.

---

## 6. Putting it together — why PASP matters

Combining §2 and §4 gives the practical picture:

| Deployment regime                                        | Naive reverser | PASP (with hint) |
| -------------------------------------------------------- | --------------:| ----------------:|
| Full-name pseudonyms, generic prompts                    | 0% false-attribution | 0% false-attribution |
| **First-name pseudonyms, 6 LLMs**                        | **2–32% false-attribution** (median 12%) | **0% false-attribution** |
| Free-form tasks, 13 frontier LLMs                        | would reverse all bare mentions ambiguously | median 100%, mean 96.4% wrapped retention |

The interesting case is first-name pseudonyms: the regime where PASP's
cryptographic guarantee converts a 2–32%-of-responses vulnerability
(depending on which LLM is behind the gateway — Claude Opus 2%, Llama
3.3 32%) into uniform 0%. Full-name pseudonyms are accidentally safer
under naive reversal, but PASP makes safety explicit and portable
across deployment choices you might not have audited — you don't need
to prove a low collision rate, HMAC does it for you.

## Caveats

- Latency + retention + attack measured via Venice AI's proxy to real
  Anthropic / OpenAI / Google / xAI / Meta / Alibaba / Zhipu endpoints.
  Llama-3 is untested — extending the matrix is the obvious next step.
- Temperature 0.3 for retention, 0.9 for attack-frequency (higher-temp
  generates more diverse names → higher collision).
- English-language prompts only. Non-Latin scripts may tokenize
  differently; retention could degrade.
- Attack frequency measured on one LLM's generation patterns; other
  LLMs may produce different collision rates.
