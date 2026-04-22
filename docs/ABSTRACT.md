# Draft abstract

Working text for an arXiv preprint / workshop submission. Placeholders
`[X]` / `[Y]` / `[Z]` are filled in from `BENCHMARKS.md` once the
frontier + utility runs complete.

---

## Title

**veilstream: Provenance-Anchored Streaming Pseudonymization for LLM
Chat**

## Abstract

Chat gateways that send user inputs to third-party LLMs routinely
pseudonymize PII before transmission and de-pseudonymize LLM responses
before presenting them to the user. Every existing library for this
task (Presidio, LLM Guard, LiteLLM-Presidio, LangChain
`PresidioReversibleAnonymizer`) suffers from a shared latent flaw: the
return path reverses any surface-match of a vault pseudonym,
regardless of whether the LLM actually referenced the intended
entity. An LLM generating text that *coincidentally* contains a
pseudonym — e.g. a common name the vault happens to use as a fake
value — causes the gateway to mis-attribute generic model output to a
real user, a privacy failure inserted by the gateway rather than
prevented by it.

We introduce **Provenance-Anchored Streaming Pseudonymization
(PASP)**, a wire-format extension that wraps each reversible pseudonym
with a short HMAC-derived anchor: `⟦ HMAC(k, p)[:4] : p ⟧`. Reversal
is gated on the presence of a valid anchor; under the HMAC-PRF
assumption, an LLM without session-key access forges a valid
anchor with probability `≤ |A|^{-m} + negl(λ)` per inspection
position (`≈ 10^{-6}` for the 4-char default). Algorithmically PASP is
a wire-format change — the streaming deanonymizer (a trie + active
walk-frontier, proven equivalent to batch substitution for any
chunking) is unchanged.

Empirically, we measure two things. First, in a first-name-pseudonym
deployment under a naive (legacy) reverser, the false-attribution
attack fires in **2–32% of responses (median 12%)** to generic
creative-writing prompts, varying 16× across 6 LLMs tested
(Claude Opus 2%, venice-uncensored 9%, GPT-5.4 10%, GPT-4o 14%,
Qwen-235B-instruct 14%, Llama 3.3 70B 32%). PASP converts every
row to 0%. Second,
anchor retention across 13 frontier LLMs (Claude Opus 4.7 & Sonnet
4.6; GPT-5.4, GPT-5.4-mini, & GPT-4o; Gemini 3 Pro & Flash; Grok 4.20
& 4.1-fast; Llama 3.3 70B; Qwen 235B instruct & thinking; GLM 4.7) —
the fraction of LLM-generated entity mentions that preserve the
wrapper — has **median 100% and mean 96.4% with a brief
system-prompt hint** (8 of 13 models hit exactly 100%); passive
retention (no hint) is **median 11.1%**. Failure mode is safe: when
the LLM strips the wrapper, the deanonymizer declines to reverse (the
user sees the fake name, not a mis-attributed real one). A utility
ablation across 6 models × 5 tasks × 450 calls shows that PASP
wrapping produces **no meaningful degradation** in LLM response length
or entity engagement (A-vs-C deltas: ≤ 6 words, ≤ 0.32 mentions,
confusion rate essentially unchanged).

The implementation is open source (Apache 2.0, ~2.5K lines of Python,
80 tests including 500+ Hypothesis property cases) and released as
`veilstream` on GitHub. All benchmarks are reproducible from the
repo using a Venice AI API key.

## Where to submit

- **PoPETs artifact track** — single-mechanism contribution, strong
  empirical evaluation, reproducible artifact. Good fit.
- **WPES** — workshop on privacy in the electronic society. Practical
  focus matches.
- **ACSAC artifact** — security-systems focus.
- **arXiv (cs.CR / cs.CL)** — baseline preprint venue; should do this
  regardless.

## Claims-vs-evidence audit

| Claim | Evidence |
| --- | --- |
| "Every existing library has the false-attribution flaw" | docs/RELATED_WORK.md table; source-code review of each |
| "PASP forgery bound ≤ \|A\|^{-m} + negl(λ)" | docs/CORRECTNESS.md §2, Theorem 2.1 (reduction) |
| "Streaming output = batch output for any chunking" | docs/CORRECTNESS.md §1, Theorem 1.1 + 500+ Hypothesis cases |
| "Attack fires 2–32% (median 12%) across 6 LLMs" | benchmarks/attack_frequency_firstname.py + benchmarks/attack_frequency_multi.py, 100 prompts × 5 seeds × 6 models = 3000 calls |
| "Retention median 100% / mean 96.4% across 13 LLMs" | benchmarks/retention_frontier.py, 650 calls, 0 errors |
| "Utility neutral" | benchmarks/utility.py, 450 calls across 6 models, Δwords ≤ 6, Δmentions ≤ 0.32 |

## TODO before submission

- [x] Finalize retention numbers (docs/BENCHMARKS.md §4).
- [x] Utility ablation with LLM-as-judge scoring (docs/BENCHMARKS.md §5).
- [ ] Formalize the streaming-equivalence proof in Lean / Coq for a
      camera-ready version (stretch goal).

*Note.* Venice AI is a routing proxy — our "Claude Opus 4.7",
"GPT-5.4", "Gemini 3 Pro" etc. calls reach the real upstream endpoints
at Anthropic / OpenAI / Google. So the 13-model retention matrix is
already multi-provider; no need to call each provider's SDK directly
to defend against "Venice-specific quirk" concerns.
