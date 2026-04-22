# Related work

Where veilstream sits among existing PII-for-LLM libraries and the
academic literature on streaming / anonymization.

## Direct comparisons — PII-for-LLM libraries

| Library | Streaming reverse? | Session vault | Provenance / anchors | False-attribution defense |
| ------- | :----------------: | :-----------: | :------------------: | :-----------------------: |
| **Microsoft Presidio** | ✗ (batch) | ✗ (stateless) | ✗ | ✗ |
| **LLM Guard** | ✗ (requires full response) | ✓ (`Vault`) | ✗ (UUID-style placeholders) | ✗ |
| **LiteLLM Presidio guardrail** | ✗ (`output_parse_pii` post-response) | partial | ✗ | ✗ |
| **LangChain `PresidioReversibleAnonymizer`** | ✗ (single-shot) | ✓ (instance counter) | placeholder-shaped only | ✗ |
| **veilstream** (this) | ✓ | ✓ | ✓ (HMAC-anchored) | ✓ |

### Detail

**Microsoft Presidio.** The de-facto Python PII detector + anonymizer.
Batch-oriented: `AnalyzerEngine.analyze(text)` + `AnonymizerEngine.anonymize(spans)`
return a whole string or a list of transformations. No built-in streaming,
no session concept, reversal via `DeanonymizeEngine` operates on full
post-response strings. Excellent detector, but the reverse path is not
streaming.

**LLM Guard.** Has `Vault` for session-scoped pseudonym ↔ real pairs and
`Deanonymize` scanners that restore values — but they operate over the
complete LLM response, not a token stream. A user watching the reply
render sees pseudonyms until the response finishes and the full-string
reverse runs. Placeholders are UUID-shaped (`[REDACTED_PERSON_2a3f…]`),
which are not cryptographically tied to the session; anyone can produce
a substring that looks like one.

**LiteLLM's Presidio guardrail.** The `output_parse_pii` option replaces
pseudonyms only after the full response is collected. Streaming works,
but the user sees pseudonyms in the intermediate renders. No session
vault semantics.

**LangChain `PresidioReversibleAnonymizer`.** Uses a per-instance
counter to produce stable placeholders (`<PERSON_0>`, `<PERSON_1>`).
RAG-flavored — expects one pass over a document, then one reverse pass.
No streaming. The placeholder syntax gives a weak provenance signal but
is trivially forgeable by an LLM (write `<PERSON_42>` and get
whatever entity 42 is).

### What's common across all four

All four reverse by surface-matching the pseudonym against the LLM's
output. None of them have a mechanism to distinguish *"the LLM is
referring to the entity we injected"* from *"the LLM coincidentally
produced a string matching the pseudonym shape"*. That gap is the
false-attribution attack (see [`THREAT_MODEL.md`](THREAT_MODEL.md) A2,
empirically measured in [`BENCHMARKS.md`](BENCHMARKS.md) §2).

## veilstream's contributions vs. each

1. **Streaming reversal that matches batch output** — we prove this
   (CORRECTNESS §1 / Theorem 1.1). The frontier-based algorithm handles
   chunk-straddling pseudonyms correctly; the naïve prefix rule is
   broken by overlapping keys (see CORRECTNESS §1.4).

2. **PASP — cryptographic provenance anchors.** Each reversible
   pseudonym is wrapped as `⟦ HMAC(k, p)[:4] : p ⟧`. Only fully-anchored
   matches are reversed; the LLM cannot produce a valid anchor without
   the session key. Closes the false-attribution attack that every
   library above silently has.

3. **Pluggable protocol layout.** `Detector`, `Policy`, `Operator`,
   `SessionStore` are all one-method (or near-one-method) protocols.
   Swap Privacy Filter for Presidio, or Faker operators for a custom
   format-preserving encryption operator — same interface.

## Academic anchors

### Multi-pattern string matching

Our streaming algorithm is a specialization of **streaming Aho-Corasick**
(Aho & Corasick, 1975) adapted for the "emit what is confirmed"
setting rather than "report all matches." Classical AC reports every
match at every position; we need to delay emission until we can prove
no later character will change earlier output. The frontier + confirmation
construction formalizes that delay.

### LLM watermarking

Kirchenbauer et al. (*"A Watermark for Large Language Models"*, 2023)
and Aaronson's unreleased algorithm watermark **LLM output** for
post-hoc detection. PASP is orthogonal: we watermark **inputs** to the
LLM (injected pseudonyms) so we can identify them when they come back.
Both use unforgeability under a PRF assumption but for different goals.

### Pseudonymization formalisms

**Format-preserving encryption** (Dworkin, NIST SP 800-38G; BPS,
FF1/FF3) produces ciphertexts indistinguishable from plaintexts under
a chosen format. PASP is complementary: we reserve unforgeability for
the *provenance* of the pseudonym, not the pseudonym itself. The
pseudonym can be any format (Faker, FPE ciphertext, UUID, whatever);
the anchor proves we injected it.

**Differential privacy for LLM prompts**
(Li et al., Ghazi et al., Du et al. — various 2023–2025 works) add
noise to embeddings or outputs. Different privacy model: bounding
information leakage *into* the LLM, not disambiguating the *return*
path. Composes with veilstream cleanly — DP-protected prompts can
still be anchored for return-path provenance.

### Session-state approaches

LLM Guard's `Vault` pattern is the closest precedent for our
per-session bidirectional map. We extend it with (a) a 256-bit secret
`session_key` used only for anchor derivation, (b) operator-held
per-session state (e.g., the date-shift delta) that keeps relative
timing consistent across turns, and (c) never re-detecting prior
turns, which is both a perf and correctness improvement.

## What's genuinely new (best we can tell)

Cryptographic provenance markers for *entity-level reversal* in a
streaming LLM gateway. We searched:

- ACM / IEEE / arXiv for "PII pseudonymization LLM reversible
  streaming," "entity watermarking prompts," "anchored reversal
  anonymization LLM"
- the documentation and source of the four libraries above
- Anthropic / OpenAI prompt-caching / privacy-adjacent blog posts

We did not find prior work that binds an HMAC-derived token to each
pseudonym and gates reversal on its presence. Closest relatives:

- **LangChain placeholders** — use structure, not cryptography.
- **Kirchenbauer watermarks** — LLM output, not LLM input.
- **Opaque-token databases** (common in CRM / healthcare) — use random
  tokens as pseudonyms directly, not wrappers around realistic
  pseudonyms. Loses LLM utility.

If you know of prior work we missed, please open an issue — we want
the citation.
