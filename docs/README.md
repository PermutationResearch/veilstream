# veilstream — documentation

Deep docs, proofs, benchmarks. If you just want to use the library, the
repository [README](../README.md) has what you need.

## Map

- [CORRECTNESS.md](CORRECTNESS.md) — the two invariants and their
  proofs. §1 is the streaming-equivalence theorem for the
  deanonymizer; §2 is the anchor-unforgeability reduction for PASP.
- [THREAT_MODEL.md](THREAT_MODEL.md) — actors (user, application, LLM
  provider, LLM output, operator), attacks A1–A7, per-attack
  mitigations and residuals. Read this before deploying.
- [BENCHMARKS.md](BENCHMARKS.md) — latency (§1), false-attribution
  attack-fire rates (§2), structured-task retention (§3), free-form
  retention across 7 Venice LLMs (§4), combined "why PASP matters"
  table (§5).

## Reading order

If you're evaluating veilstream for production:
`THREAT_MODEL.md` → `BENCHMARKS.md` → `CORRECTNESS.md`.

If you're reviewing it academically:
`CORRECTNESS.md` → `BENCHMARKS.md` → `THREAT_MODEL.md`.

If you're reading the source:
`CORRECTNESS.md` §1 before `src/veilstream/stream.py`,
`CORRECTNESS.md` §2 before `src/veilstream/vault.py` +
`src/veilstream/session.py`.
