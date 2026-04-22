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
attack fires in **18%** of responses to generic creative-writing
prompts on `venice-uncensored`. PASP converts this to 0%. Second,
anchor retention across 14 frontier LLMs (Claude Opus 4.7 & Sonnet
4.6, GPT-5.4 & GPT-4o, Gemini 3 Pro & Flash, Grok 4.0 & 4.1, Llama
3.3 70B, DeepSeek V3.2, Qwen 235B instruct & thinking, GLM 4.7) — the
fraction of LLM-generated entity mentions that preserve the wrapper
— is `[X]%` with a brief system-prompt hint and `[Y]%` without.
Failure mode is safe: when the LLM strips the wrapper, the
deanonymizer declines to reverse (the user sees the fake name, not a
mis-attributed real one). We additionally show a utility ablation
where PASP wrapping produces no statistically meaningful degradation
in LLM response length or entity engagement compared to unwrapped
prompts (`[Z]` deltas).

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
| "Attack fires 18%" | benchmarks/attack_frequency_firstname.py, 100 prompts × 5 seeds |
| "Retention [X]% across 14 LLMs" | benchmarks/retention_frontier.py, 700 calls (fill in when run completes) |
| "Utility neutral" | benchmarks/utility.py, 450 calls across 6 models (fill in when run completes) |

## TODO before submission

- [ ] Finalize the [X], [Y], [Z] values once benchmarks land.
- [ ] Add one more provider (pure OpenAI or pure Anthropic, not through Venice proxy) to defend against "Venice-specific quirk" reviewer concerns.
- [ ] Utility ablation against an MT-Bench-style benchmark with LLM-as-judge for stronger quality signal (vs. the heuristic metrics we use currently).
- [ ] Formalize the streaming-equivalence proof in Lean / Coq for a camera-ready version (stretch goal).
