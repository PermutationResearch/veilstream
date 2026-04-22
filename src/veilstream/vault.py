"""Per-session vault: bidirectional real <-> pseudonym mapping with policy metadata.

A ``VaultState`` stores everything needed to round-trip a conversation's
pseudonymization without re-running the detector on prior turns. Entries are
keyed by ``(label, normalized_real_value)`` so the same real value produces
the same pseudonym inside a session.

Non-reversible categories (e.g. ``secret``) are intentionally absent from
``pseudo_to_real`` so a stream response can never leak a real value back.

The vault also holds a per-session 256-bit secret (``session_key``) used by
Provenance-Anchored Streaming Pseudonymization (PASP). When a session runs
in ``anchored`` mode each pseudonym is wrapped with an HMAC-derived anchor
on the wire; the deanonymizer only reverses fully-anchored occurrences. An
LLM cannot synthesize a valid anchor without access to the key, so
coincidental pseudonym substrings in LLM output will not be reversed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field
from typing import Any


def normalize_key(label: str, value: str) -> str:
    """Canonical lookup key for vault entries.

    Casefold + collapse internal whitespace. This accepts occasional
    collisions (e.g. "Jordan" vs "JORDAN") in exchange for consistent
    pseudonym reuse when the LLM echoes back a differently-cased variant.
    """
    collapsed = " ".join(value.split())
    return f"{label}\x1f{collapsed.casefold()}"


# PASP wrap format. Unicode mathematical double brackets are rare in natural
# text and tokenize deterministically under modern BPE tokenizers, so they
# are unlikely to be produced coincidentally by an LLM or stripped by
# whitespace normalization. Format: ⟦{anchor}:{pseudonym}⟧ (single atomic unit).
PASP_OPEN = "⟦"   # ⟦
PASP_SEP = ":"
PASP_CLOSE = "⟧"  # ⟧
PASP_DEFAULT_ANCHOR_LEN = 4


def compute_anchor(session_key: bytes, pseudonym: str, length: int = PASP_DEFAULT_ANCHOR_LEN) -> str:
    """Derive a short, LLM-friendly anchor from the session key and pseudonym.

    HMAC-SHA256 -> lowercase base32 truncated to ``length`` chars. Alphabet is
    [a-z2-7] (32 possibilities per char), so a 4-char anchor is 20 bits of
    entropy. The probability that an LLM output coincidentally contains the
    full ``⟦anchor:pseudonym⟧`` pattern for any particular vault entry without
    seeing the key is bounded by 32**(-length) per inspection position.
    """
    if length <= 0:
        raise ValueError("anchor length must be positive")
    digest = hmac.new(session_key, pseudonym.encode("utf-8"), hashlib.sha256).digest()
    # base32 encoding is alphanumeric, safe through tokenization, case-insensitive
    # on the wire (we lowercase so a tokenizer-casing LLM mangles less).
    return base64.b32encode(digest).decode("ascii").lower()[:length]


def wrap_pasp(pseudonym: str, anchor: str) -> str:
    """Wrap a pseudonym into its on-the-wire anchored form."""
    return f"{PASP_OPEN}{anchor}{PASP_SEP}{pseudonym}{PASP_CLOSE}"


@dataclass(slots=True)
class VaultEntry:
    label: str
    real: str
    pseudonym: str
    reversible: bool
    created_at: float = field(default_factory=time.time)


@dataclass(slots=True)
class VaultState:
    """Mutable bidirectional map scoped to a single session."""

    session_id: str
    real_to_entry: dict[str, VaultEntry] = field(default_factory=dict)
    pseudo_to_real: dict[str, str] = field(default_factory=dict)
    # Extra slots for operator-held per-session state (date shift, url salt, etc.)
    operator_state: dict[str, Any] = field(default_factory=dict)
    # Per-session 256-bit secret used to derive PASP anchors. Random at
    # construction; preserved across store load/save (pickled).
    session_key: bytes = field(default_factory=lambda: secrets.token_bytes(32))

    def get_pseudonym(self, label: str, real: str) -> str | None:
        entry = self.real_to_entry.get(normalize_key(label, real))
        return entry.pseudonym if entry is not None else None

    def get_entry(self, label: str, real: str) -> VaultEntry | None:
        """Full entry including the ``reversible`` flag. Prefer this over
        :meth:`get_pseudonym` when deciding whether to wrap the result."""
        return self.real_to_entry.get(normalize_key(label, real))

    def remember(self, label: str, real: str, pseudonym: str, reversible: bool) -> None:
        key = normalize_key(label, real)
        entry = VaultEntry(label=label, real=real, pseudonym=pseudonym, reversible=reversible)
        self.real_to_entry[key] = entry
        if reversible:
            self.pseudo_to_real[pseudonym] = real

    def reverse_map(self) -> dict[str, str]:
        """Live pseudonym -> real mapping used to build the stream-deanonymizer trie."""
        return dict(self.pseudo_to_real)

    def anchored_reverse_map(self, anchor_length: int = PASP_DEFAULT_ANCHOR_LEN) -> dict[str, str]:
        """PASP reverse map: ``⟦anchor:pseudonym⟧`` -> real value.

        Only includes reversible entries. The deanonymizer keyed on this will
        reverse *only* the wrapped form, ignoring any bare ``pseudonym``
        substring in the LLM output — removing false-attribution attacks.
        """
        out: dict[str, str] = {}
        for pseudonym, real in self.pseudo_to_real.items():
            anchor = compute_anchor(self.session_key, pseudonym, anchor_length)
            out[wrap_pasp(pseudonym, anchor)] = real
        return out

    def anchor_for(self, pseudonym: str, length: int = PASP_DEFAULT_ANCHOR_LEN) -> str:
        return compute_anchor(self.session_key, pseudonym, length)

    def snapshot(self) -> dict[str, dict[str, str]]:
        """Plain-dict view for audit/debug."""
        return {
            key: {
                "label": entry.label,
                "real": entry.real,
                "pseudonym": entry.pseudonym,
                "reversible": str(entry.reversible),
            }
            for key, entry in self.real_to_entry.items()
        }

    def clear(self, *, rotate_key: bool = False) -> None:
        """Reset vault state for this session.

        By default the ``session_key`` is preserved so any in-flight
        PASP wrappers the gateway has already emitted remain reversible
        on the return path. Pass ``rotate_key=True`` only when you
        explicitly want to invalidate every outstanding anchor (e.g.,
        the session has ended and its key should be destroyed).
        """
        self.real_to_entry.clear()
        self.pseudo_to_real.clear()
        self.operator_state.clear()
        if rotate_key:
            self.session_key = secrets.token_bytes(32)


__all__ = [
    "PASP_CLOSE",
    "PASP_DEFAULT_ANCHOR_LEN",
    "PASP_OPEN",
    "PASP_SEP",
    "VaultEntry",
    "VaultState",
    "compute_anchor",
    "normalize_key",
    "wrap_pasp",
]
