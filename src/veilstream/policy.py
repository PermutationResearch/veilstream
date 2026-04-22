"""Policy: maps detector labels to operators.

The eight Privacy Filter categories each get their own operator. Defaults
follow the table in the spec:

    private_person   -> FakerNameOperator (reversible)
    private_email    -> FakerEmailOperator (reversible)
    private_phone    -> FakerPhoneOperator (reversible)
    private_address  -> FakerCoarseAddressOperator (reversible, "City, ST")
    private_url      -> UrlAliasOperator (reversible, stable hash alias)
    private_date     -> DateShiftOperator (reversible, ±30 days)
    account_number   -> RedactOperator (irreversible)
    secret           -> RedactOperator (irreversible, never in pseudo_to_real)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

try:  # pragma: no cover
    from faker import Faker
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "veilstream requires the 'faker' package. Install with: pip install faker"
    ) from exc

from .operators import (
    DateShiftOperator,
    FakerCoarseAddressOperator,
    FakerEmailOperator,
    FakerNameOperator,
    FakerPhoneOperator,
    RedactOperator,
    UrlAliasOperator,
)
from .vault import VaultState

# The eight Privacy Filter labels.
LABELS: tuple[str, ...] = (
    "account_number",
    "private_address",
    "private_email",
    "private_person",
    "private_phone",
    "private_url",
    "private_date",
    "secret",
)


@runtime_checkable
class Operator(Protocol):
    reversible: bool

    def apply(self, real: str, label: str, vault: VaultState) -> str: ...


@dataclass(slots=True, frozen=True)
class OperatorResult:
    pseudonym: str
    reversible: bool


@dataclass(slots=True)
class Policy:
    """Routes a detected span's label to its operator."""

    operators: dict[str, Operator] = field(default_factory=dict)
    default_operator: Operator | None = None

    def operator_for(self, label: str) -> Operator:
        op = self.operators.get(label, self.default_operator)
        if op is None:
            raise KeyError(f"No operator configured for label {label!r}")
        return op

    def apply(self, real: str, label: str, vault: VaultState) -> OperatorResult:
        op = self.operator_for(label)
        return OperatorResult(
            pseudonym=op.apply(real, label, vault),
            reversible=op.reversible,
        )

    @classmethod
    def default(cls, *, faker_seed: int | None = None, url_salt: str = "veilstream") -> "Policy":
        # Instance-level seeding — ``Faker.seed()`` is class-global and would
        # race with any other Policy instance in the same process.
        faker = Faker()
        if faker_seed is not None:
            faker.seed_instance(faker_seed)
        return cls(
            operators={
                "private_person": FakerNameOperator(faker=faker),
                "private_email": FakerEmailOperator(faker=faker),
                "private_phone": FakerPhoneOperator(faker=faker),
                "private_address": FakerCoarseAddressOperator(faker=faker),
                "private_url": UrlAliasOperator(salt=url_salt),
                "private_date": DateShiftOperator(rng_seed=faker_seed),
                "account_number": RedactOperator("[REDACTED_ACCOUNT]"),
                "secret": RedactOperator("[REDACTED_SECRET]"),
            },
            default_operator=RedactOperator("[REDACTED]"),
        )

    @classmethod
    def strict(cls) -> "Policy":
        """Redact everything. Irreversible. Nothing leaves the gateway."""
        return cls(
            operators={label: RedactOperator(f"[REDACTED_{label.upper()}]") for label in LABELS},
            default_operator=RedactOperator("[REDACTED]"),
        )


__all__ = ["LABELS", "Operator", "OperatorResult", "Policy"]
