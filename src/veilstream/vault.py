"""Per-session vault: bidirectional real <-> pseudonym mapping with policy metadata.

A ``VaultState`` stores everything needed to round-trip a conversation's
pseudonymization without re-running the detector on prior turns. Entries are
keyed by ``(label, normalized_real_value)`` so the same real value produces
the same pseudonym inside a session.

Non-reversible categories (e.g. ``secret``) are intentionally absent from
``pseudo_to_real`` so a stream response can never leak a real value back.
"""

from __future__ import annotations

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

    def get_pseudonym(self, label: str, real: str) -> str | None:
        entry = self.real_to_entry.get(normalize_key(label, real))
        return entry.pseudonym if entry is not None else None

    def remember(self, label: str, real: str, pseudonym: str, reversible: bool) -> None:
        key = normalize_key(label, real)
        entry = VaultEntry(label=label, real=real, pseudonym=pseudonym, reversible=reversible)
        self.real_to_entry[key] = entry
        if reversible:
            self.pseudo_to_real[pseudonym] = real

    def reverse_map(self) -> dict[str, str]:
        """Live pseudonym -> real mapping used to build the stream-deanonymizer trie."""
        return dict(self.pseudo_to_real)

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

    def clear(self) -> None:
        self.real_to_entry.clear()
        self.pseudo_to_real.clear()
        self.operator_state.clear()


__all__ = ["VaultEntry", "VaultState", "normalize_key"]
