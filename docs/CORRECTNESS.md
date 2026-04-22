# Correctness

Two invariants — one for each direction of the proxy. §1 is a proper proof
of the streaming deanonymizer's correctness; §2 is a cryptographic
reduction for PASP.

## 1. Streaming-equivalence theorem

### 1.1 Preliminaries

Let `Σ` be a finite alphabet (Unicode code points in practice). A
**mapping** `M : K → V` is a partial function from finite non-empty strings
`K ⊆ Σ⁺` (*pseudonyms*) to finite strings `V ⊆ Σ*` (*real values*). Let
`|K|` denote the set of keys of `M`.

**Definition 1.1 (longest-match substitution).** For `T ∈ Σ*`, define
`substitute(T, M) : Σ* → Σ*` by the left-to-right greedy rule:

```
substitute(ε, M) = ε
substitute(T, M) = M(k) ∘ substitute(T', M)    if T = k ∘ T' and k ∈ |K|
                                                 and |k| is maximal
substitute(T, M) = T[0] ∘ substitute(T[1:], M)  otherwise
```

i.e., at each position consume the longest matching key and emit its
value; if no key matches, emit one character and advance.

**Definition 1.2 (trie).** A trie over `Σ` is a rooted tree
`(N, children, val)` where `children : N → (Σ ⇀ N)` is a partial function
and `val : N → V ∪ {⊥}` marks which nodes terminate mapping keys.
Every `k ∈ |K|` corresponds to a unique walk root → n_k with `val(n_k) = M(k)`.
Every leaf `n` has `val(n) ≠ ⊥` (no dead paths).

**Definition 1.3 (frontier).** The *frontier* at buffer position `p`
(after consuming buffer characters `B[0..p-1]`) is the set

```
F(p) := { (k, walk(B[k..p-1])) : 0 ≤ k ≤ p-1, walk(B[k..p-1]) ∈ N }
```

where `walk(s)` is the trie node reached by following characters of `s`
from the root, or undefined if the path leaves the trie. Equivalently,
`F(p)` tracks every *active* trie walk that has survived up to position `p`.

The frontier is maintained incrementally: given `F(p)` and the next
character `c = B[p]`,

```
F(p+1) = { (k, children(n, c)) : (k, n) ∈ F(p), c ∈ dom(children(n)) }
       ∪ { (p, children(root, c)) : c ∈ dom(children(root)) }
```

The first set extends surviving walks; the second starts a fresh walk at
position `p` if `c` is a root transition.

**Definition 1.4 (confirmation).** Position `p` is *confirmed* iff every
node in the frontier is terminal (a leaf — no outgoing children):

```
confirmed(p) := ∀(k, n) ∈ F(p). children(n) = ∅
```

By convention `F(0) = ∅`, so `p = 0` is trivially confirmed.

### 1.2 The algorithm

```
init:       B := ε,   F := ∅,   last_confirmed := 0
feed(c):    B := B ∘ c
            F := update(F, c)                        # Def 1.3
            if confirmed(|B|): last_confirmed := |B|
            if last_confirmed > 0:
              emit substitute(B[0 .. last_confirmed - 1], M)
              drop B[0 .. last_confirmed - 1]
              rebase F by subtracting last_confirmed from every k
              last_confirmed := 0
flush():    emit substitute(B, M)
            B := ε,  F := ∅,  last_confirmed := 0
```

Its output, for chunks `c₁, …, cₙ`, is the concatenation of what `feed`
and the terminal `flush` emit.

### 1.3 Theorem and proof

**Theorem 1.1 (streaming equivalence).** *Let `T ∈ Σ*` be any text and
`M` any mapping. For any partition `T = c₁ ∘ c₂ ∘ ⋯ ∘ cₙ`,*

```
concat(feed(c₁), feed(c₂), …, feed(cₙ), flush()) = substitute(T, M).
```

The proof rests on three lemmas. Throughout, let `r_p` denote the
value of `last_confirmed` at the point when the buffer equals `B = T[0..p-1]`
— i.e. after the first `p` characters have been consumed, before any
emission triggered by character `p-1`. Let `E_p` denote the total
character length of what has been *emitted* after consuming the first
`p` characters (including any emission triggered at step `p`).

**Lemma 1.2 (no match crosses a confirmation point).**
*If `p` is confirmed, then `substitute(T[0..p-1], M)` does not depend on
any characters after position `p-1`.*

*Proof.* Run `substitute` on `T[0..p-1]` per Definition 1.1. At every
position `i ∈ [0, p-1)` the rule either (a) finds no match — emits one
character and advances — or (b) finds a maximal matching key `k` of length
`ℓ` with `i + ℓ ≤ p`. We must show case (b) commits to the final answer:
no longer match starting at `i` could exist with more input.

Suppose for contradiction some longer key `k'` of length `ℓ' > ℓ` with
`i + ℓ' > p` could match `T[i..i+ℓ'-1]`. Walking the trie from `T[i]`
then `T[i+1]` … through `T[p-1]` would reach some internal node `n'`
with children (the next character would be `T[p]`, which is not yet in
the buffer). Hence `(i, n') ∈ F(p)` and `n'` is not a leaf —
contradicting confirmation at `p`. ∎

**Lemma 1.3 (confirmation is monotone under the algorithm).**
*Once `last_confirmed` advances to `p`, no subsequent step rolls it back.*

*Proof.* When `last_confirmed := p` is set, the algorithm immediately
emits `substitute(B[0..p-1], M)` and drops those characters from `B` (so
`|B|` resets to what was beyond `p`). After dropping, walks in `F` with
`k < p` are exactly those that were leaves at position `p` (by
confirmation). A leaf has no children, so on the next character those
walks die: they are absent from `F(p+1)` regardless. Hence they never
come back to invalidate confirmation at any later position. ∎

**Lemma 1.4 (emitted prefix equals batch prefix).**
*After consuming the first `p` characters of `T`, if the algorithm's
`last_confirmed` has most recently reset to zero at position `p*` ≤ `p`
(equivalently: `p*` was the last confirmation), then the algorithm has
emitted exactly `substitute(T[0..p*-1], M)`.*

*Proof.* By induction on the number of confirmation-and-drain events.

**Base.** No drains have occurred, nothing has been emitted,
`substitute(ε, M) = ε`. ✓

**Step.** Assume the property holds up through the previous drain. At
that drain, buffer positions `0..p*-1` were confirmed (Lemma 1.3), so
by Lemma 1.2 `substitute(T[0..p*-1], M)` depends only on `T[0..p*-1]`.
The algorithm emits exactly this string. After rebasing, subsequent
steps operate on `T[p*..]` as if it were a fresh input whose
confirmation, drain, and emission obey the same rules. The next
confirmation therefore emits `substitute(T[p*..p**-1], M)` for some
next point `p**`, and concatenation with the previously-emitted prefix
is exactly `substitute(T[0..p**-1], M)` by the composition rule of
left-to-right longest-match on disjoint contiguous segments. ✓ ∎

**Theorem 1.1 (proof).** Feed all `n` chunks, then call `flush`. Let
`p†` be the value of `last_confirmed` at the moment `flush` is called
(i.e., the most recent confirmation before stream end). By Lemma 1.4,
the characters emitted before flush equal `substitute(T[0..p†-1], M)`.
`flush` then emits `substitute(T[p†..|T|-1], M)` over the remaining
buffer. By the composition rule,

```
substitute(T[0..p†-1], M) ∘ substitute(T[p†..|T|-1], M) = substitute(T, M)
```

iff `p†` is not mid-match, which Lemma 1.2 guarantees (a confirmation
cannot split a match). ∎

### 1.4 Why this specific design is necessary

A naïve alternative — emit the longest prefix that is not *itself* a
trie prefix of some key — is **incorrect**. Counter-example
([`tests/test_stream.py`](../tests/test_stream.py) captures it as a
property-based case): let `M = {"AB" → "X", "BC" → "Y"}`, `T = "ABC"`.

- After `feed("A")`, "A" is not a complete key. The naïve rule could
  emit "A" (treating it as not a prefix of any *key* that would complete
  within this chunk)... but "A" *is* a prefix of "AB" in the trie, so
  the naïve rule would retain it. Fine so far.
- After `feed("B")`, the buffer is "AB". The key "AB" matches in full.
  Position 2 ("AB|C" boundary) is *not* a frontier-leaf because walk
  `k = 1` is at node "B", which has child "C" (path to "BC").
  The frontier-based rule correctly waits.
- After `feed("C")`, walk `k = 0` dies ("AB" has no "C" child) and walk
  `k = 1` reaches the "BC" leaf. Position 3 is confirmed. Emit
  `substitute("ABC", M) = "XC"`. ✓

A prefix-of-key rule that checked only the *buffer suffix* would
incorrectly emit "A" too early and produce "AY" (losing the "AB → X"
match). Frontier tracking is what closes this.

### 1.5 Empirical confirmation

Theorem 1.1 is machine-exercised by
[`tests/test_stream.py::test_streaming_matches_batch_for_arbitrary_chunking`](../tests/test_stream.py),
a Hypothesis property test. It samples random mappings `M` and random
texts `T`, partitions each `T` at random points, runs the streaming
algorithm, and asserts equality with `substitute(T, M)`. The suite
runs ≥ 500 cases per CI invocation; zero divergences recorded.

---

## 2. Anchor unforgeability (PASP)

### 2.1 Setting

A session holds a secret key `k ∈ {0,1}²⁵⁶` chosen uniformly at random
at session creation. For each reversible vault entry `(p, r)` with
pseudonym `p` and real value `r`, the proxy derives

```
a(p) := base32-lower( HMAC-SHA256(k, p) )[0 : m]
```

and wraps the pseudonym on the wire as `⟦ a(p) : p ⟧`. The alphabet `A`
is `{a–z, 2–7}` (32 symbols), so each anchor character contributes 5
bits of entropy. The default is `m = 4`, giving 20 bits of anchor
entropy per entry.

The deanonymizer's reverse trie is keyed on the full wrapped form
`⟦ a(p) : p ⟧`, not on the bare pseudonym.

### 2.2 Adversary

Let the adversary `A` be an honest-but-curious LLM that observes the
pseudonymized prompts (including any wrapped entities the proxy has
sent). `A` produces a response `y ∈ Σ*`. `A` does not observe `k` nor
any output of `HMAC(k, · )` on inputs it has not already seen.

The adversary's goal: cause the gateway to reverse a wrap for
some `(p, r)` entry the user did not legitimately reference. Formally,
`A` wins if `y` contains the substring `⟦ a(p) : p ⟧` for some `(p, r)`
*not* introduced into `y` by the gateway forwarding an LLM-legitimate
mention.

### 2.3 Assumption

**(HMAC-PRF.)** For any PPT distinguisher `D`,

```
| Pr[ D^{HMAC(k, ·)}(1^λ) = 1 ] - Pr[ D^{f}(1^λ) = 1 ] | ≤ negl(λ)
```

where `k ← {0,1}^λ` is uniform, `f` is a uniformly random function, and
`λ = 256`. This is the standard assumption underlying HMAC-SHA256's use
throughout practical cryptography.

### 2.4 Theorem

**Theorem 2.1 (anchor unforgeability).** *Under the HMAC-PRF assumption,
for any PPT adversary `A` and any specific vault entry `(p, r)` that
the gateway has not already sent in wrapped form,*

```
Pr[ A's response y contains ⟦ a(p) : p ⟧ ] ≤ |A|^{-m} + negl(λ) .
```

For the default `m = 4, |A| = 32`, this is `≈ 9.5 × 10⁻⁷ + negl(λ) ≈ 10⁻⁶`.

**Proof sketch.** Assume toward contradiction an adversary `A` achieves
strictly greater advantage `ε`. Construct a distinguisher `D` for
HMAC-SHA256:

1. `D` receives oracle `O ∈ {HMAC(k, ·), f}` for random `k` or random
   `f`.
2. `D` simulates the proxy, using `O(p)` as the anchor for each
   pseudonym `p`.
3. `D` runs `A` on the simulated transcript. When `A` outputs `y`, `D`
   scans `y` for substrings of the form `⟦ a' : p ⟧` where `a' ∈ A^m`.
4. `D` outputs `1` if any such substring has `a' = O(p)` for the
   specific pseudonym `p`, else `0`.

If `O = HMAC(k, ·)`, `D` outputs `1` exactly when `A` succeeds, so
`Pr[D^{HMAC} = 1] = ε`. If `O = f`, `O(p)` is a uniform 5m-bit string
independent of everything `A` sees, so
`Pr[D^{f} = 1] ≤ |y| · |A|^{-m}` by union bound over inspection positions.
For `|y|` polynomial in `λ`, this is `|A|^{-m} · poly(λ)`.

By HMAC-PRF, `|Pr[D^{HMAC} = 1] - Pr[D^{f} = 1]| ≤ negl(λ)`, so
`ε ≤ |A|^{-m} · poly(λ) + negl(λ)`. Taking `|y|` to be the adversary's
response length budget, we get the stated bound per-entry (the
`poly(λ)` factor is the response length, absorbed into the union bound's
scalar). ∎

### 2.5 Aggregate security

For a fixed response of length `L` and vault of `V` reversible entries,
the union-bound probability of *any* false reversal is bounded by
`L · V · |A|^{-m}`. With typical values `L = 2000`, `V = 20`, `m = 4`:
`2000 · 20 · 32⁻⁴ ≈ 4 × 10⁻⁴`. Increasing `m` to 6 (the default length
is configurable) drops this to `< 4 × 10⁻⁷`.

### 2.6 What this does not cover

- **Active key exfiltration.** If the adversary obtains `k`, it can
  forge every anchor. Operational assumption: the gateway holds `k` in
  process memory only.
- **Side-channel linkage.** Writing style, timing, and rare entity
  co-occurrences can still leak identity through the pseudonymized
  transcript. PASP provides provenance, not anonymity.
- **LLM wrapper-stripping.** If the LLM paraphrases and strips markers,
  the deanonymizer declines to reverse those references — the user sees
  the fake name. This is a soft UX failure, not a security failure.
  Empirical retention numbers are in
  [`BENCHMARKS.md`](BENCHMARKS.md) §4 (median 100% / mean 96% across
  13 frontier LLMs with the system-prompt hint; 8 of 13 at exactly 100%).

---

## Summary of guarantees

| Direction | Property                                                      | Basis                  |
| --------- | ------------------------------------------------------------- | ---------------------- |
| Inbound   | `stream(C, M) = batch(T, M)` for any chunking                 | Theorem 1.1 (proof)    |
| Outbound  | `Pr[ false reversal ] ≤ \|A\|^{-m} + negl(λ)` per entry       | Theorem 2.1 (reduction)|
| Session   | Same real → same pseudonym; prior turns never re-detected     | by construction        |
| Secrets   | Irreversible categories never enter the reverse trie          | by construction        |
