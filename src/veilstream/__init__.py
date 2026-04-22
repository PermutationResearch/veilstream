"""veilstream — streaming PII proxy for LLM chat with provenance-anchored reversal."""

from __future__ import annotations

from .detector import Detector, HFDetector, Span
from .policy import Operator, OperatorResult, Policy
from .proxy import PrivacyProxy
from .session import Message, Session
from .stores.base import SessionStore
from .stores.memory import InMemoryStore
from .vault import VaultEntry, VaultState, compute_anchor, wrap_pasp

__version__ = "0.1.0"

__all__ = [
    # Facade
    "PrivacyProxy",
    # Session + state
    "Session",
    "Message",
    "VaultState",
    "VaultEntry",
    # Policy + operators
    "Policy",
    "Operator",
    "OperatorResult",
    # Detector protocol + default implementation
    "Detector",
    "HFDetector",
    "Span",
    # Stores
    "SessionStore",
    "InMemoryStore",
    # PASP primitives (for custom integrations / testing)
    "compute_anchor",
    "wrap_pasp",
    # Version
    "__version__",
]
