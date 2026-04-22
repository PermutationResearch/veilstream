"""Per-conversation orchestration.

A ``Session`` ties together:

- a session-scoped ``VaultState`` (bidirectional real <-> pseudonym map);
- a ``Detector`` that identifies PII spans in each new user turn;
- a ``Policy`` that dispatches each span to the appropriate operator;
- a pseudonymized message history that can be replayed to the LLM verbatim
  without ever re-running the detector on prior turns.

Spec guarantees preserved here:

- Same real value -> same pseudonym within a session (``Vault.get_pseudonym``).
- Never re-detect prior turns (history stores already-pseudonymized strings).
- ``secret``-category matches never enter ``pseudo_to_real`` so a stream
  response can't leak them back.
"""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from typing import TYPE_CHECKING, TypedDict

from .detector import Detector, Span
from .policy import Policy
from .stream import StreamDeanonymizer, build_trie, substitute
from .vault import PASP_DEFAULT_ANCHOR_LEN, VaultState, wrap_pasp

if TYPE_CHECKING:
    from .stores.base import SessionStore


class Message(TypedDict):
    role: str
    content: str


class Session:
    """Stateful conversation handler for one session_id."""

    def __init__(
        self,
        *,
        session_id: str,
        detector: Detector,
        policy: Policy,
        store: "SessionStore",
        ttl_seconds: int = 60 * 60 * 24,
        max_buffer: int = 1024,
        anchored: bool = False,
        anchor_length: int = PASP_DEFAULT_ANCHOR_LEN,
    ) -> None:
        self._session_id = session_id
        self._detector = detector
        self._policy = policy
        self._store = store
        self._ttl = ttl_seconds
        self._max_buffer = max_buffer
        self._anchored = anchored
        self._anchor_length = anchor_length
        existing = store.get(session_id)
        self._vault: VaultState = existing if existing is not None else VaultState(session_id)
        self._history: list[Message] = []
        self._pending_user: Message | None = None

    @property
    def anchored(self) -> bool:
        return self._anchored

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def pseudonymized_history(self) -> list[Message]:
        return list(self._history)

    # ----- single-turn API -----

    def pseudonymize(self, text: str) -> str:
        """Detect PII, mint pseudonyms, and return a safe version of ``text``.

        Also stashes the pseudonymized user turn; it is appended to
        ``pseudonymized_history`` when ``record_assistant_turn`` (or
        ``deanonymize_stream``) is called. Calling ``pseudonymize``
        twice in a row without an intervening assistant turn replaces
        the pending user turn — the earlier call's turn is discarded.
        This is intentional for "user edits their message" flows; if
        you need both turns in history, call ``record_assistant_turn``
        (with an empty string) between them.
        """
        if not text:
            self._pending_user = {"role": "user", "content": text}
            return text
        spans = self._detector.detect(text)
        result = self._apply_spans(text, spans)
        self._pending_user = {"role": "user", "content": result}
        self._persist()
        return result

    def deanonymize(self, text: str) -> str:
        if not text:
            return text
        trie = build_trie(self._current_reverse_map())
        return substitute(text, trie)

    def _current_reverse_map(self) -> dict[str, str]:
        """Pick the reverse map matching the active mode.

        - ``anchored``: keys are ``⟦anchor:pseudonym⟧``. Reversal requires
          both the pseudonym AND a valid HMAC-derived anchor, so LLM output
          that coincidentally contains a pseudonym substring cannot be
          mistakenly reversed (false-attribution is structurally prevented).
        - ``unanchored``: legacy behavior — keys are bare pseudonyms.
        """
        if self._anchored:
            return self._vault.anchored_reverse_map(self._anchor_length)
        return self._vault.reverse_map()

    def record_assistant_turn(self, pseudonymized_content: str) -> None:
        """Commit the pending user turn and append an assistant turn to history.

        ``pseudonymized_content`` is the *raw* LLM output (still in pseudonym
        space). Storing pseudonymized form means future turns never re-run
        the detector on prior content.
        """
        if self._pending_user is not None:
            self._history.append(self._pending_user)
            self._pending_user = None
        self._history.append({"role": "assistant", "content": pseudonymized_content})
        self._persist()

    # ----- streaming API -----

    async def deanonymize_stream(
        self, chunks: AsyncIterable[str]
    ) -> AsyncIterator[str]:
        """Stream the LLM's pseudonymized output as deanonymized chunks.

        On stream completion — including early termination via exception
        — auto-records the accumulated pseudonymized output as the
        assistant turn, so a stream that errors halfway through still
        commits a turn to history and does not leave ``_pending_user``
        dangling for the next call.
        """
        deanon = StreamDeanonymizer(self._current_reverse_map(), max_buffer=self._max_buffer)
        raw_accum: list[str] = []
        try:
            async for chunk in chunks:
                raw_accum.append(chunk)
                out = deanon.feed(chunk)
                if out:
                    yield out
            tail = deanon.flush()
            if tail:
                yield tail
        finally:
            self.record_assistant_turn("".join(raw_accum))

    # ----- vault inspection -----

    def vault_snapshot(self) -> dict[str, dict[str, str]]:
        return self._vault.snapshot()

    def clear(self) -> None:
        self._vault.clear()
        self._history.clear()
        self._pending_user = None
        self._store.delete(self._session_id)

    # ----- internals -----

    def _apply_spans(self, text: str, spans: list[Span]) -> str:
        if not spans:
            return text
        # 1. Tidy each span's edges. Privacy Filter has three reliable quirks:
        #    (a) a leading tokenization space (" Jordan" at [6,13]);
        #    (b) trailing sentence punctuation glommed onto the entity
        #        (" Reed." or "415-555-0101.");
        #    (c) occasional bleed of a following word into email/url spans
        #        (".com or"). For labels that forbid internal whitespace we
        #        truncate at the first internal space to recover.
        trimmed: list[Span] = []
        trailing_punct = ".,;:!?)\"']}>"
        no_space_labels = {"private_email", "private_url"}
        for sp in spans:
            start, end = sp["start"], sp["end"]
            raw = text[start:end]
            lead = len(raw) - len(raw.lstrip())
            new_start = start + lead
            new_end = end
            # Truncate email/url at first internal whitespace.
            if sp["label"] in no_space_labels:
                body = text[new_start:new_end]
                ws_idx = -1
                for i, ch in enumerate(body):
                    if ch.isspace():
                        ws_idx = i
                        break
                if ws_idx >= 0:
                    new_end = new_start + ws_idx
            # Trim trailing whitespace.
            while new_end > new_start and text[new_end - 1].isspace():
                new_end -= 1
            # Trim trailing sentence punctuation.
            while new_end > new_start and text[new_end - 1] in trailing_punct:
                new_end -= 1
            if new_end <= new_start:
                continue
            trimmed.append(
                Span(
                    label=sp["label"],
                    start=new_start,
                    end=new_end,
                    text=text[new_start:new_end],
                )
            )
        # 2. Sort and drop overlaps (first/longest wins).
        ordered = sorted(trimmed, key=lambda s: (s["start"], -(s["end"] - s["start"])))
        pruned: list[Span] = []
        cursor = 0
        for sp in ordered:
            if sp["start"] < cursor:
                continue
            pruned.append(sp)
            cursor = sp["end"]
        # 3. Merge adjacent same-label spans separated only by a short run of
        #    whitespace — the model reliably splits "Jordan Reed" into two
        #    ``private_person`` spans and "415-555-0101" into two ``private_phone``
        #    spans. Treating each half as its own entity would mint distinct
        #    pseudonyms ("Alice Smith" + "Bob Jones") for one real person.
        merged: list[Span] = []
        for sp in pruned:
            if merged:
                last = merged[-1]
                gap = text[last["end"] : sp["start"]]
                if last["label"] == sp["label"] and (gap == "" or (len(gap) <= 2 and gap.isspace())):
                    merged[-1] = Span(
                        label=last["label"],
                        start=last["start"],
                        end=sp["end"],
                        text=text[last["start"] : sp["end"]],
                    )
                    continue
            merged.append(sp)
        # 4. Emit with pseudonyms substituted in.
        out: list[str] = []
        pos = 0
        for sp in merged:
            out.append(text[pos : sp["start"]])
            out.append(self._pseudonym_for(sp["text"], sp["label"]))
            pos = sp["end"]
        out.append(text[pos:])
        return "".join(out)

    def _pseudonym_for(self, real: str, label: str) -> str:
        existing = self._vault.get_entry(label, real)
        if existing is not None:
            # Carry the stored reversibility — an irreversible entry must
            # stay un-anchored even if this session is in anchored mode.
            return self._render(existing.pseudonym, reversible=existing.reversible)
        result = self._policy.apply(real, label, self._vault)
        self._vault.remember(label, real, result.pseudonym, result.reversible)
        return self._render(result.pseudonym, reversible=result.reversible)

    def _render(self, pseudonym: str, *, reversible: bool) -> str:
        """Wire format for a pseudonym. Anchors only reversible entries in
        anchored mode — irreversible redactions stay as plain tokens so they
        cannot be even syntactically reversed."""
        if not self._anchored or not reversible:
            return pseudonym
        anchor = self._vault.anchor_for(pseudonym, self._anchor_length)
        return wrap_pasp(pseudonym, anchor)

    def _persist(self) -> None:
        self._store.put(self._session_id, self._vault, self._ttl)


__all__ = ["Message", "Session"]
