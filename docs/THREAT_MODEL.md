# Threat model

This document states what veilstream defends against, what it doesn't, and
why — so deployers can decide whether the library fits their setting.

## Actors

| Actor            | Trust | Access                                                              |
| ---------------- | ----- | ------------------------------------------------------------------- |
| **User**         | —     | Sends raw chat input; sees deanonymized responses                   |
| **Application**  | Trusted | Runs veilstream; holds detector, policy, vault, session keys       |
| **LLM provider** | Honest-but-curious | Sees pseudonymized prompts + pseudonymized conversation history |
| **LLM output**   | Untrusted | May contain hallucinated, paraphrased, or coincidental content    |
| **Operator**     | Trusted | Deploys and audits the gateway                                     |

The application is trusted — it must be, since it terminates plaintext
PII. The LLM provider is the primary adversary modeled here: they see
everything we send and could correlate. The LLM's *output* is treated as
potentially hostile even under an honest provider, because the model can
hallucinate or paraphrase in ways that break naive reversal.

## Attacks considered

### A1. LLM-provider passive observation of outbound prompts

**Attack.** The LLM provider logs every prompt.

**Mitigation (partial).** Pseudonyms replace raw PII before the prompt
leaves the gateway. The provider sees fake names, fake emails, fake
phones, shifted dates, hash-aliased URLs, and redacted secrets.

**Residual.** Structural and stylistic signal remains: sentence length,
topic, rare co-occurrences, writing style, timing. A sophisticated
aggregator could re-identify users over many sessions. veilstream does
**not** defend against this — it's a data-minimization tool, not an
anonymization system.

### A2. False attribution via LLM-output coincidence

**Attack.** The LLM generates a token sequence that happens to match one
of our pseudonyms (because Faker picked a common name the LLM also
produces generically). A naive streaming reverser would substitute the
real value into a context the LLM never intended, mis-attributing the
statement to the real user.

**Concrete example.** Vault: `"Alice Smith" ← Jordan Reed`. LLM replies:
*"For instance, someone like Alice Smith would…"*. Legacy libraries
(Presidio, LLM Guard, LiteLLM, LangChain Reversible, veilstream
unanchored mode) reverse to *"someone like Jordan Reed would…"* — a
false attribution inserted by the gateway.

**Mitigation (PASP — anchored mode).** Each reversible pseudonym is
wrapped with an HMAC-derived anchor `⟦a:p⟧` where `a = HMAC(k, p)[:4]`
and `k` is a per-session secret. The deanonymizer only reverses the
fully-anchored form. An LLM cannot forge a valid `a` without `k`; bare
pseudonym occurrences in the output are left untouched.

**Residual.** If the LLM strips the marker (paraphrases, quotes without
the wrapper), that legitimate reference is not reversed — the user sees
the fake name in that spot. This is a UX degradation, not a privacy
leak. Measured retention rates are in `benchmarks/retention.py` —
typically 95–100% on mainstream LLMs.

### A3. LLM forging an anchor

**Attack.** The LLM deliberately emits a substring shaped like `⟦a:p⟧`,
trying to get the gateway to reverse it.

**Mitigation (PASP).** The LLM does not hold the session key. Under the
HMAC-PRF assumption, the probability of generating a valid anchor `a`
for a specific pseudonym `p` is `|A|^{-m}` — ~`10^{-6}` for `m=4`. Over
a 2 KB response with `O(L)` inspection positions, union-bound ~`10^{-3}`
probability of any false wrap. See `docs/CORRECTNESS.md` §2.

**Residual.** An active LLM compromise that exfiltrates the key defeats
this. Assumed out of scope.

### A4. LLM provider subpoena / breach

**Attack.** The LLM provider is compelled to disclose logged prompts, or
suffers a breach.

**Mitigation.** Prompts in the provider's logs contain pseudonyms, not
real PII. A dump of those logs is not a dump of your users' PII.

**Residual.** Linkage attacks via A1 residuals still apply.

### A5. Cross-session leakage

**Attack.** An attacker with access to two sessions (same or different
users) tries to correlate entities across them — e.g. the LLM caches
"Alice Smith" from session A and it surfaces in session B.

**Mitigation.** Each session has its own random 32-byte key. The same
real value gets different pseudonyms across sessions. The same pseudonym
across sessions gets different anchors. Cross-session trie entries
cannot match.

**Residual.** If the LLM provider memoizes across sessions at the
text layer and somehow echoes session-A content into session-B
responses, the session-B deanonymizer will not reverse anything it
didn't mint — but the pseudonymized leak from A still exposes
session-A's fake name to session-B's user. This is exotic and requires
an LLM provider behaving pathologically.

### A6. Vault compromise on the gateway

**Attack.** The gateway is breached; vault is dumped.

**Mitigation.** None — the vault is meant to be readable on the
gateway. If the gateway is compromised, PII is compromised.

**Residual.** Everything in the vault. Deploy with standard server
hygiene.

### A7. Secret category leakage

**Attack.** LLM echoes something like "I noticed you wrote
`[REDACTED_SECRET]`" back. A naive reverser might substitute the real
secret.

**Mitigation.** `secret`-category matches are never placed in the
pseudonym→real map. There is no key in the reverse trie that could fire
on `[REDACTED_SECRET]`. In anchored mode, irreversible categories are
additionally not wrapped, so even a forged wrapper around
`[REDACTED_SECRET]` would not resolve to anything.

**Residual.** If the raw secret was in the user's prompt but the
detector failed to tag it, it goes out in the clear. Detection
coverage is bounded by the model's recall. See `docs/CORRECTNESS.md` and
detector-vendor docs for known gaps.

## Out of scope

- **Anonymization guarantees** (k-anonymity, DP). We do not claim them.
- **Adversarial fine-tuning of the LLM to invert pseudonyms.** Requires
  a different threat model (trust in the provider is no longer HBC).
- **Protection during prompt construction in user code.** If the
  application logs the raw user turn before passing it through
  `pseudonymize`, that log is a separate attack surface.
- **Fuzzing attacks that exhaust detector timeouts.** Rate-limit at the
  application layer.
