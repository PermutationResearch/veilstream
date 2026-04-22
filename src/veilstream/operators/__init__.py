"""Operators turn a matched real value into a pseudonym (or redaction)."""

from __future__ import annotations

from .date_ops import DateShiftOperator
from .faker_ops import (
    FakerAddressOperator,
    FakerCoarseAddressOperator,
    FakerEmailOperator,
    FakerNameOperator,
    FakerPhoneOperator,
    UrlAliasOperator,
)
from .redact import RedactOperator

__all__ = [
    "DateShiftOperator",
    "FakerAddressOperator",
    "FakerCoarseAddressOperator",
    "FakerEmailOperator",
    "FakerNameOperator",
    "FakerPhoneOperator",
    "RedactOperator",
    "UrlAliasOperator",
]
