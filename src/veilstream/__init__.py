"""veilstream: streaming PII proxy for LLM chat, built on OpenAI's privacy-filter."""

from __future__ import annotations

from .policy import Operator, OperatorResult, Policy
from .proxy import PrivacyProxy
from .session import Session
from .stores.memory import InMemoryStore
from .vault import VaultState

__version__ = "0.1.0"

__all__ = [
    "InMemoryStore",
    "Operator",
    "OperatorResult",
    "Policy",
    "PrivacyProxy",
    "Session",
    "VaultState",
    "__version__",
]
