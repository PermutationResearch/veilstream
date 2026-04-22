"""Irreversible redaction operator — used for secrets and account numbers."""

from __future__ import annotations

from dataclasses import dataclass

from ..vault import VaultState


@dataclass(slots=True, frozen=True)
class RedactOperator:
    """Replace the real value with a fixed placeholder. Never reversed."""

    placeholder: str
    reversible: bool = False

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        return self.placeholder
