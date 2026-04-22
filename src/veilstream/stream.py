"""Streaming pseudonym reversal.

Given a pseudonym -> real-value mapping, consume arbitrary string chunks from
an LLM and emit the deanonymized text as soon as it is provably safe — i.e.
no pending trie walk could still extend to produce a longer match with future
data. Partial pseudonyms straddling a chunk boundary stay in a rolling
buffer until disambiguated or until the stream ends (:meth:`flush`).

The algorithm maintains a *frontier* of active trie walks. After consuming
each character we advance every walk; walks whose next character is not in
the trie die. A position ``p`` in the buffer is *confirmed* (safe to emit)
when every surviving walk is at a leaf node — no future character can extend
any match that starts before ``p``. We track the largest such ``p`` and
drain up to it at the end of each ``feed``.
"""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator, Iterable, Iterator, Mapping


class _TrieNode:
    __slots__ = ("children", "value")

    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.value: str | None = None


class PseudonymTrie:
    """Case-sensitive trie mapping pseudonyms to their real values."""

    __slots__ = ("root", "_size")

    def __init__(self) -> None:
        self.root: _TrieNode = _TrieNode()
        self._size: int = 0

    def __len__(self) -> int:
        return self._size

    def insert(self, pseudonym: str, real: str) -> None:
        if not pseudonym:
            return
        node = self.root
        for ch in pseudonym:
            nxt = node.children.get(ch)
            if nxt is None:
                nxt = _TrieNode()
                node.children[ch] = nxt
            node = nxt
        if node.value is None:
            self._size += 1
        node.value = real

    def longest_match(self, text: str, start: int = 0) -> tuple[int, str | None]:
        """Return ``(length, real_value)`` for the longest pseudonym at ``text[start:]``.

        ``length`` is 0 and ``real_value`` is ``None`` when no pseudonym starts there.
        """
        node = self.root
        best_len = 0
        best_value: str | None = None
        i = start
        n = len(text)
        while i < n:
            child = node.children.get(text[i])
            if child is None:
                break
            node = child
            i += 1
            if node.value is not None:
                best_len = i - start
                best_value = node.value
        return best_len, best_value


def build_trie(mapping: Mapping[str, str]) -> PseudonymTrie:
    trie = PseudonymTrie()
    for pseudo, real in mapping.items():
        trie.insert(pseudo, real)
    return trie


def substitute(text: str, trie: PseudonymTrie) -> str:
    """Replace pseudonyms in ``text`` with their real values (longest-match, left-to-right)."""
    if len(trie) == 0 or not text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        length, value = trie.longest_match(text, i)
        if length > 0 and value is not None:
            out.append(value)
            i += length
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


class StreamDeanonymizer:
    """Incrementally reverse pseudonyms in a character stream.

    Call :meth:`feed` with each chunk and emit whatever it returns. Call
    :meth:`flush` when the stream ends to drain anything still in the buffer.

    ``max_buffer`` caps worst-case memory if a chunk somehow produces a live
    prefix longer than any real pseudonym; on overflow the buffer is
    force-drained (running :func:`substitute` over whatever is held).
    """

    def __init__(self, mapping: Mapping[str, str], *, max_buffer: int = 1024) -> None:
        if max_buffer <= 0:
            raise ValueError("max_buffer must be positive")
        self._trie: PseudonymTrie = build_trie(mapping)
        self._empty: bool = len(self._trie) == 0
        self._max_buffer: int = max_buffer
        self._buffer: str = ""
        self._frontier: list[tuple[int, _TrieNode]] = []
        self._last_confirmed: int = 0

    def feed(self, chunk: str) -> str:
        if self._empty:
            return chunk
        if not chunk:
            return ""
        for ch in chunk:
            self._consume(ch)
        if len(self._buffer) > self._max_buffer:
            forced = substitute(self._buffer, self._trie)
            self._buffer = ""
            self._frontier = []
            self._last_confirmed = 0
            return forced
        return self._drain_confirmed()

    def flush(self) -> str:
        if self._empty or not self._buffer:
            self._buffer = ""
            self._frontier = []
            self._last_confirmed = 0
            return ""
        tail = substitute(self._buffer, self._trie)
        self._buffer = ""
        self._frontier = []
        self._last_confirmed = 0
        return tail

    def reset(self) -> None:
        self._buffer = ""
        self._frontier = []
        self._last_confirmed = 0

    def _consume(self, ch: str) -> None:
        self._buffer += ch
        position = len(self._buffer) - 1
        new_frontier: list[tuple[int, _TrieNode]] = []
        for k, node in self._frontier:
            nxt = node.children.get(ch)
            if nxt is not None:
                new_frontier.append((k, nxt))
        root_child = self._trie.root.children.get(ch)
        if root_child is not None:
            new_frontier.append((position, root_child))
        self._frontier = new_frontier
        # len(buffer) is confirmed iff no active walk could still extend.
        if all(not node.children for _, node in self._frontier):
            self._last_confirmed = len(self._buffer)

    def _drain_confirmed(self) -> str:
        r = self._last_confirmed
        if r == 0:
            return ""
        emit = substitute(self._buffer[:r], self._trie)
        self._buffer = self._buffer[r:]
        # Walks starting before r were leaves at position r and died on the next
        # character; surviving entries have k >= r. Rebase to the trimmed buffer.
        self._frontier = [(k - r, node) for k, node in self._frontier if k >= r]
        self._last_confirmed = 0
        return emit

    def process_iter(self, chunks: Iterable[str]) -> Iterator[str]:
        for chunk in chunks:
            out = self.feed(chunk)
            if out:
                yield out
        tail = self.flush()
        if tail:
            yield tail

    async def process_async(self, chunks: AsyncIterable[str]) -> AsyncIterator[str]:
        async for chunk in chunks:
            out = self.feed(chunk)
            if out:
                yield out
        tail = self.flush()
        if tail:
            yield tail


__all__ = [
    "PseudonymTrie",
    "StreamDeanonymizer",
    "build_trie",
    "substitute",
]
