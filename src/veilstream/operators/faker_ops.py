"""Faker-backed reversible pseudonyms for people, emails, phones, addresses, URLs.

Each operator is a tiny callable with ``apply(real, label, vault)``. The
faker instance is shared across all operators in a Policy so a seed
meaningfully fixes the whole session.

Pseudonym uniqueness inside a session is handled by the vault (same real ->
same pseudonym). These operators only need to mint a fresh pseudonym when
the vault asks. To avoid minting the same fake for two distinct reals, we
keep a per-session ``operator_state`` set of already-used pseudonyms.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

try:  # pragma: no cover - import guard
    from faker import Faker
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "veilstream requires the 'faker' package. Install with: pip install faker"
    ) from exc

from ..vault import VaultState


def _used_set(vault: VaultState, key: str) -> set[str]:
    seen = vault.operator_state.get(key)
    if not isinstance(seen, set):
        seen = set()
        vault.operator_state[key] = seen
    return seen


def _mint_unique(gen: Any, used: set[str], cap: int = 64) -> str:
    """Call ``gen()`` up to ``cap`` times looking for a value not already in
    ``used``. If every attempt collides, return the last draw anyway — the
    caller accepts at-most-cap uniqueness in exchange for bounded work."""
    if cap <= 0:
        cap = 1
    candidate = str(gen())
    if candidate not in used:
        used.add(candidate)
        return candidate
    for _ in range(cap - 1):
        candidate = str(gen())
        if candidate not in used:
            used.add(candidate)
            return candidate
    # Exhausted cap; accept the last (possibly duplicate) draw.
    used.add(candidate)
    return candidate


@dataclass(slots=True)
class FakerNameOperator:
    faker: Faker
    reversible: bool = True

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        used = _used_set(vault, "__names__")
        return _mint_unique(self.faker.name, used)


@dataclass(slots=True)
class FakerEmailOperator:
    faker: Faker
    reversible: bool = True

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        used = _used_set(vault, "__emails__")
        return _mint_unique(self.faker.email, used)


@dataclass(slots=True)
class FakerPhoneOperator:
    faker: Faker
    reversible: bool = True

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        used = _used_set(vault, "__phones__")
        return _mint_unique(self.faker.phone_number, used)


@dataclass(slots=True)
class FakerAddressOperator:
    """Full faker address (multi-line collapsed to one line)."""

    faker: Faker
    reversible: bool = True

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        used = _used_set(vault, "__addresses__")

        def gen() -> str:
            return " ".join(self.faker.address().splitlines())

        return _mint_unique(gen, used)


@dataclass(slots=True)
class FakerCoarseAddressOperator:
    """Coarsen to ``City, ST`` — preserves locality without street-level detail."""

    faker: Faker
    reversible: bool = True

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        used = _used_set(vault, "__coarse_addresses__")

        def gen() -> str:
            return f"{self.faker.city()}, {self.faker.state_abbr()}"

        return _mint_unique(gen, used)


@dataclass(slots=True)
class UrlAliasOperator:
    """Stable, hash-derived URL alias that keeps the host schema intact."""

    salt: str = ""
    reversible: bool = True

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        parsed = urlparse(real if "://" in real else f"https://{real}")
        digest = hashlib.sha256(f"{self.salt}:{real}".encode()).hexdigest()[:10]
        host = parsed.netloc or parsed.path or "link"
        # Replace the real host with a short alias under example.com to avoid
        # accidental outbound navigation in rendered chat UIs.
        return f"https://link-{digest}.example.com"
