"""Date operator — shift all dates in a session by a consistent random delta.

Preserves relative timing across the conversation so the LLM can still
reason about sequences ("a week later", "the following month") without
seeing the true dates.

Parsing is intentionally conservative — covers ISO (2026-04-22),
slash-dates, and common long-form (``April 22, 2026``). Unparseable dates
are redacted rather than left as-is.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..vault import VaultState

_ISO = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$")
_SLASH = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\s*$")
_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_LONGFORM = re.compile(
    r"^\s*([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})?\s*$"
)


def _parse(value: str) -> tuple[date, str] | None:
    """Try to parse a date. Return ``(date, format_tag)`` or None on failure."""
    m = _ISO.match(value)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), "iso"
        except ValueError:
            return None
    m = _SLASH.match(value)
    if m:
        mo, d, y = int(m[1]), int(m[2]), int(m[3])
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d), "slash"
        except ValueError:
            return None
    m = _LONGFORM.match(value)
    if m:
        name = m[1].lower()
        if name in _MONTHS:
            try:
                y = int(m[3]) if m[3] else datetime.now().year
                return date(y, _MONTHS[name], int(m[2])), "longform"
            except ValueError:
                return None
    return None


def _format(d: date, tag: str) -> str:
    if tag == "iso":
        return d.isoformat()
    if tag == "slash":
        return f"{d.month}/{d.day}/{d.year}"
    # longform
    return d.strftime("%B %-d, %Y") if hasattr(d, "strftime") else d.isoformat()


@dataclass(slots=True)
class DateShiftOperator:
    """Shift every parsed date by a per-session delta drawn uniformly in ``[-N, N]``.

    Falls back to a fixed redaction for unparseable values so the detector's
    false-positives don't leak through.
    """

    max_shift_days: int = 30
    rng_seed: int | None = None
    fallback: str = "[REDACTED_DATE]"
    reversible: bool = True

    def _delta(self, vault: VaultState) -> int:
        existing = vault.operator_state.get("__date_shift__")
        if isinstance(existing, int):
            return existing
        # Prefer the vault's 256-bit secret ``session_key`` over the
        # caller-supplied ``session_id`` (which may be sequential or
        # timestamp-derived and therefore enumerable by an observer).
        # ``rng_seed`` is honored if explicitly set, for reproducibility
        # in tests.
        if self.rng_seed is not None:
            rng = random.Random(self.rng_seed)
        else:
            import hashlib
            import hmac as _hmac

            digest = _hmac.new(vault.session_key, b"date_shift_v1", hashlib.sha256).digest()
            rng = random.Random(int.from_bytes(digest[:8], "big"))
        delta = rng.randint(-self.max_shift_days, self.max_shift_days)
        # Avoid the pathological zero-shift case that would leak dates.
        if delta == 0:
            delta = self.max_shift_days or 1
        vault.operator_state["__date_shift__"] = delta
        return delta

    def apply(self, real: str, label: str, vault: VaultState) -> str:
        parsed = _parse(real)
        if parsed is None:
            return self.fallback
        d, tag = parsed
        shifted = d + timedelta(days=self._delta(vault))
        return _format(shifted, tag)
