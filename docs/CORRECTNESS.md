# Correctness

Two invariants, one for each direction of the proxy.

## 1. Streaming-equivalence (inbound / deanonymization)

**Claim.** For any text `T`, any `pseudonym → real` mapping `M`, and any
partition of `T` into chunks `c1, c2, …, cn`:

```
concat(feed(c1), feed(c2), …, feed(cn), flush()) == substitute(T, M)
```

where `substitute(T, M)` replaces pseudonyms left-to-right, longest-match, in
one pass over the complete string `T`.

This is the property a streaming PII reverser must satisfy — *"streaming
output equals batch output"* — otherwise chunk boundaries leak or corrupt
data.

### Reduction to a local invariant

The streaming algorithm (`stream.py`) maintains a *frontier* — the set of
trie walks `(k, node)` where `k` is a position in the buffer and `node` is
the trie node reached by walking `buffer[k:]` from the root. After each
character is consumed, the frontier evolves:

- each existing `(k, node)` whose next character has a child in `node`
  extends to `(k, node.children[ch])`; others die;
- a new walk `(position, root.children[ch])` starts if `ch` is a root child.

Define a buffer position `p` as **confirmed** when every walk in the
frontier at position `p` is at a leaf node (has no children). At a confirmed
position no future character can extend any walk that started before `p`,
so `substitute(buffer[:p], M)` is the final output for that prefix.

The algorithm emits `substitute(buffer[:p], M)` and drops walks with `k < p`
(all of which were leaves and die on the next character anyway).

### Proof sketch

We show that the streamed output agrees with `substitute(T, M)` position by
position. Let `r_i` denote the largest confirmed position after consuming
characters `T[0..i]`.

**Lemma 1 (confirmation is monotone).** For all `i`, `r_{i+1} ≥ r_i`. Once
a position is confirmed, no future character can retro-invalidate it — the
walks that made it confirmed are leaves and simply die.

**Lemma 2 (substitute agrees on confirmed prefixes).**
`substitute(T[:r_i], M) == substitute(T, M)[:offset(i)]` where `offset(i)`
is the length of the substituted prefix. By longest-match, any match that
starts at some `k < r_i` must end at or before `r_i` — otherwise there
would be an active (non-leaf) walk at position `r_i`, contradicting
confirmation. So the matches in `T[:r_i]` are unaffected by `T[r_i:]`.

**Lemma 3 (end-of-stream flushes correctly).** `flush()` calls
`substitute(buffer, M)` on whatever remains. At stream end there is no
further context, so longest-match on the residual buffer is the correct
final resolution of any hanging walks.

Combining Lemma 2 applied repeatedly with Lemma 3, the concatenated
streamed output equals `substitute(T, M)`. ∎

### Empirical check

`tests/test_stream.py::test_streaming_matches_batch_for_arbitrary_chunking`
runs ~400 Hypothesis-generated cases: random `M`, random `T`, random
chunkings. The batch/stream equivalence is checked on every sample. The
suite has found zero divergences.

## 2. Anchor unforgeability (PASP — outbound / return path)

**Setting.** A session has a secret 256-bit key `k`. An honest-but-curious
LLM receives a pseudonymized prompt in which each reversible entity is
wrapped as `⟦a:p⟧` where `a = HMAC(k, p)[:m]` in a base-32 alphabet `A`
(32 characters), truncated to `m` chars.

**Claim.** The probability that an LLM-generated response contains the
substring `⟦a:p⟧` (exactly the wrapped form) for any specific
`(pseudonym, real)` vault entry, *without* the LLM having seen a wrapped
mention of that entry in any prompt, is bounded by:

```
Pr[ false-wrap ] ≤ |A|^{-m} · P(p appears in response)
```

For the default `m = 4`, `|A|^{-m} = 32^{-4} ≈ 9.5 × 10^{-7}`. Reducing `m`
linearly reduces unforgeability; increasing it grows exponentially.

### Reduction

If an adversary could generate a valid anchor `a` for a chosen pseudonym
`p` without the key `k`, that would distinguish HMAC-SHA256 from a random
function — contradicting the PRF assumption of HMAC. Truncating the output
to `m` chars reduces the distinguisher's advantage to `|A|^{-m}` per
attempt, which compounds linearly with the number of attempts an LLM could
plausibly make within a single response (at most `O(response_length)`).

For a 2 KB response and `m = 4`, the union-bound probability of *any* false
wrap is ≤ `2000 · 32^{-4} ≈ 2 × 10^{-3}`. Still negligible, and this is the
loose case. Per-entry probability is the one that matters operationally,
and it's ~`10^{-6}`.

### What this prevents

The deanonymizer keys its trie on `⟦a:p⟧`, not on `p`. With PASP enabled,
a reverse substitution can only fire if the LLM's output contains the
correctly-anchored wrapper. If the LLM coincidentally writes the pseudonym
`p` (perhaps because `p` is a common Faker name that also appears in the
LLM's training data), that bare occurrence is not reversed — the user sees
the fake name, not the wrong real value.

This eliminates the **false-attribution attack** — where every prior
streaming-PII-reversal library silently substitutes any surface-level match
regardless of whether the LLM meant to reference the entity.

### What this does not defend against

- **Actively-malicious LLM with key access.** If an attacker can read the
  proxy's session key (memory dump, co-tenancy attack), they can forge
  anchors. Out of scope — PASP assumes the key stays on the gateway.
- **Side-channel leakage through the pseudonymized transcript itself.**
  Writing style, timing, topic, rare entity co-occurrences can still
  identify the real entity. PASP does not claim anonymity; it claims
  provenance.
- **LLM paraphrasing.** If the LLM rewrites `⟦a:Allison Hill⟧` as "Allison"
  without the wrapper, the deanonymizer declines to reverse — the user
  sees "Allison" (the fake name) in the response. This is a soft failure;
  it reduces UX quality but does not leak the real name. Retention
  benchmarks (`benchmarks/retention.py`) measure this rate.

## Summary

| Direction | Property                                                      | Where enforced         |
| --------- | ------------------------------------------------------------- | ---------------------- |
| Inbound   | `stream(C, M) == batch(T, M)` for any chunking                | `stream.py`, proved    |
| Outbound  | Reversal requires HMAC-valid anchor; LLM cannot forge         | `vault.py`, reduction  |
| Session   | Same real → same pseudonym; prior turns never re-detected     | `session.py`, by code  |
| Secrets   | Irreversible categories never enter the pseudonym→real map    | `vault.py`, by code    |
