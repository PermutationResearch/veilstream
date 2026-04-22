# Changelog

All notable changes to this project are documented here. Format:
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). This project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased

### Fixed

- `VaultState.clear()` no longer silently rotates the session key. An
  in-progress PASP session that called `clear()` would previously
  invalidate every outstanding anchor, silently breaking reversal of
  any LLM output still in flight. Rotation is now opt-in via
  `clear(rotate_key=True)`.
- `Policy.default()` now calls `faker.seed_instance()` instead of
  `Faker.seed()`, which had class-global effect and could race with any
  other `Policy` instance in the process.
- `Session._pseudonym_for` now honors the stored `reversible` flag when
  reading from the vault cache, instead of hardcoding `reversible=True`.
  Prevents a latent hazard where a cached irreversible entry could be
  wrapped (and thus syntactically reversible) on a later turn.
- `Session.deanonymize_stream` now commits the assistant turn on
  early termination (exception from the upstream LLM generator), via
  `try/finally`. Prior behavior left `_pending_user` dangling and
  corrupted history ordering on the next turn.
- `DateShiftOperator._delta` now derives its session delta from the
  vault's 256-bit `session_key` rather than the caller-supplied
  `session_id` (which may be sequential or timestamp-derived and
  therefore enumerable). `rng_seed` still wins for reproducibility.
- `_mint_unique` in the Faker operators no longer has an
  undefined-variable fallback path when `cap <= 0`.

### Added

- Top-level exports for `Detector`, `Span`, `HFDetector`, `SessionStore`,
  `VaultEntry`, `compute_anchor`, `wrap_pasp`, `Message` — the pieces
  needed to implement custom detectors or stores without reaching into
  internal submodules.
- `py.typed` marker (PEP 561) so downstream type-checkers pick up our
  annotations.
- Four new regression tests in `tests/test_pasp.py` covering the
  fixes above.
- Unicode-alphabet property test (`test_unicode_mapping_char_by_char_matches_batch`)
  exercising the streaming-equivalence theorem on multi-codepoint keys.

## [0.1.0] — 2026-04-22

Initial release.

### Added — streaming core

- `StreamDeanonymizer` — trie + rolling-buffer deanonymization with a
  *frontier* of active trie walks. Emits characters only when all
  surviving walks are at leaves (no future token can extend any pending
  match). Provably equivalent to batch substitution for any chunking
  (`docs/CORRECTNESS.md` §1), verified by property-based tests over
  hundreds of Hypothesis-generated cases.
- `Session` — per-conversation orchestration. Same real entity maps to
  same pseudonym within a session; prior turns are stored pseudonymized
  and never re-detected.
- `PrivacyProxy` — top-level facade. Owns detector, policy, store.
- `HFDetector` — default detector wrapping `transformers.pipeline` for
  `openai/privacy-filter`. Any detector implementing
  `detect(text) -> list[Span]` can be plugged in.
- Operators for the 8 Privacy Filter categories:
  `FakerNameOperator`, `FakerEmailOperator`, `FakerPhoneOperator`,
  `FakerCoarseAddressOperator`, `FakerAddressOperator`,
  `UrlAliasOperator`, `DateShiftOperator`, `RedactOperator`.
- Session stores: `InMemoryStore` (default, thread-safe) and
  `RedisStore` (optional `[redis]` extra).

### Added — PASP (Provenance-Anchored Streaming Pseudonymization)

- `VaultState.session_key`: per-session 256-bit secret.
- `compute_anchor(session_key, pseudonym, length=4)`: HMAC-SHA256 →
  lowercase base32, truncated.
- `wrap_pasp(pseudonym, anchor)`: `⟦{anchor}:{pseudonym}⟧` wire format.
- `VaultState.anchored_reverse_map()`: trie keys for the anchored mode.
- `Session(anchored=True)` / `PrivacyProxy(anchored=True)`: opt-in PASP
  mode. Reversal requires a valid HMAC-derived anchor; bare pseudonym
  substrings in LLM output are not reversed.
- `PrivacyProxy.system_prompt_hint()`: instruction block to prepend to
  the LLM's system message so markers survive paraphrase.
- Irreversible categories (`secret`, `account_number`) are never
  wrapped in anchored mode — they cannot be reversed even
  syntactically.

### Added — documentation

- `docs/CORRECTNESS.md` — streaming-equivalence invariant + HMAC
  unforgeability reduction.
- `docs/THREAT_MODEL.md` — actors, seven distinct attacks, residuals.
- `docs/BENCHMARKS.md` — reproducible latency + retention + attack
  frequency numbers.

### Added — benchmarks

- `benchmarks/retention.py` — structured-task retention across wrapper
  formats and anchor lengths (270 calls).
- `benchmarks/retention_hard.py` — free-form-task retention with vs.
  without the system prompt hint on one LLM (50 calls × 2 conditions).
- `benchmarks/retention_multi_model.py` — parallel free-form retention
  across 7 Venice LLMs (350 calls).
- `benchmarks/retention_frontier.py` — retention across 14 frontier
  LLMs via Venice (Claude, GPT-5.4, Gemini, Grok, Llama, DeepSeek,
  Qwen, GLM).
- `benchmarks/attack_frequency.py` — false-attribution attack
  measurement, full-name Faker pseudonyms (0/100 fires).
- `benchmarks/attack_frequency_firstname.py` — same, first-name
  pseudonyms (18/100 fires).

### Added — examples

- `examples/openai_proxy.py` — single-turn + streaming against OpenAI.
- `examples/anthropic_proxy.py` — Anthropic Messages with streaming.
- `examples/venice_demo.py` — end-to-end demo with PASP against Venice.
- `examples/fastapi_gateway.py` — drop-in OpenAI-compatible proxy
  server keyed by `X-Session-Id`.

### Added — tests

80 unit tests + 2 live integration tests:
- `tests/test_stream.py` — streaming deanonymizer including 500+
  Hypothesis property-based cases.
- `tests/test_pasp.py` — anchor determinism, false-attribution attack
  blocked, session isolation, forged-anchor rejection.
- `tests/test_policy.py` — every operator.
- `tests/test_vault.py` — bidirectional mapping, normalization,
  session key.
- `tests/test_session.py` — multi-turn state, streaming orchestration.
- `tests/test_integration.py` — live end-to-end against real Privacy
  Filter checkpoint (gated behind `OPF_RUN_INTEGRATION=1`).

[0.1.0]: https://github.com/nikshepsvn/veilstream/releases/tag/v0.1.0
