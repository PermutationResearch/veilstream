"""Tests for veilstream.stream.

The core invariant: for any mapping and any text, the streaming deanonymizer
fed arbitrary chunkings of that text must produce the same bytes as
``substitute(text, trie)`` run in one shot.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from veilstream.stream import StreamDeanonymizer, build_trie, substitute


def _chunked_stream(text: str, chunks: list[int], mapping: dict[str, str]) -> str:
    """Feed ``text`` through the deanonymizer split at ``chunks`` boundaries."""
    deanon = StreamDeanonymizer(mapping)
    out: list[str] = []
    cursor = 0
    for cut in chunks:
        if cut <= cursor or cut > len(text):
            continue
        out.append(deanon.feed(text[cursor:cut]))
        cursor = cut
    if cursor < len(text):
        out.append(deanon.feed(text[cursor:]))
    out.append(deanon.flush())
    return "".join(out)


def _one_shot(text: str, mapping: dict[str, str]) -> str:
    return substitute(text, build_trie(mapping))


# ---- edge-case tests the spec enumerates ----

def test_pseudonym_split_across_chunks() -> None:
    mapping = {"Jordan Reed": "Alice Smith"}
    deanon = StreamDeanonymizer(mapping)
    first = deanon.feed("Jor")
    second = deanon.feed("dan Reed")
    tail = deanon.flush()
    # Emission timing depends on whether further data could extend the match,
    # but the concatenated output must always be the substituted string.
    assert first + second + tail == "Alice Smith"
    assert first == ""  # can't emit while "Jor" might still match nothing else


def test_pseudonym_split_mid_chunk() -> None:
    mapping = {"Alice": "Bob"}
    deanon = StreamDeanonymizer(mapping)
    # Chunk boundary in the middle of the pseudonym.
    assert deanon.feed("Ali") == ""
    assert deanon.feed("ce walked.") == "Bob walked."
    assert deanon.flush() == ""


def test_false_positive_prefix_not_substituted() -> None:
    mapping = {"Jordan": "Alice"}
    deanon = StreamDeanonymizer(mapping)
    # "Jordache" shares "Jord" with "Jordan" but is not the pseudonym.
    out = deanon.feed("Jordache walked by") + deanon.flush()
    assert out == "Jordache walked by"


def test_repeated_pseudonym_in_one_response() -> None:
    mapping = {"Jordan": "Alice"}
    text = "Jordan called Jordan about Jordan."
    assert _one_shot(text, mapping) == "Alice called Alice about Alice."
    deanon = StreamDeanonymizer(mapping)
    assert deanon.feed(text) + deanon.flush() == "Alice called Alice about Alice."


def test_pseudonym_at_end_of_stream_no_trailing_whitespace() -> None:
    mapping = {"Alice": "Bob"}
    deanon = StreamDeanonymizer(mapping)
    # Ends mid-name (no trailing punctuation/whitespace).
    first = deanon.feed("Hi Al")
    second = deanon.feed("ice")
    tail = deanon.flush()
    assert first == "Hi "
    assert first + second + tail == "Hi Bob"


def test_pseudonym_at_end_needs_flush_when_extendable() -> None:
    # When the pseudonym is a prefix of a longer one, the trie can't commit
    # to the match until either more data arrives or flush() is called.
    mapping = {"Alice": "Bob", "Alice Smith": "Person1"}
    deanon = StreamDeanonymizer(mapping)
    assert deanon.feed("Hi Alice") == "Hi "
    assert deanon.flush() == "Bob"


def test_empty_vault_fast_passthrough() -> None:
    deanon = StreamDeanonymizer({})
    assert deanon.feed("anything goes") == "anything goes"
    assert deanon.flush() == ""


def test_overlapping_pseudonyms_longest_wins() -> None:
    mapping = {"Jordan": "Alice", "Jordan Reed": "Alice Smith"}
    assert _one_shot("Jordan Reed walked", mapping) == "Alice Smith walked"
    assert _one_shot("Jordan walked", mapping) == "Alice walked"

    deanon = StreamDeanonymizer(mapping)
    got = deanon.feed("Jordan Reed walked") + deanon.flush()
    assert got == "Alice Smith walked"


def test_overlapping_pseudonyms_streamed_char_by_char() -> None:
    mapping = {"Jordan": "Alice", "Jordan Reed": "Alice Smith"}
    deanon = StreamDeanonymizer(mapping)
    out: list[str] = []
    for ch in "Jordan Reed then Jordan alone.":
        out.append(deanon.feed(ch))
    out.append(deanon.flush())
    assert "".join(out) == "Alice Smith then Alice alone."


def test_unicode_pseudonyms() -> None:
    mapping = {"Zoë Müller": "Person A", "東京": "City 1"}
    deanon = StreamDeanonymizer(mapping)
    text = "Zoë Müller visited 東京 last week"
    assert deanon.feed(text) + deanon.flush() == "Person A visited City 1 last week"


def test_emoji_in_pseudonym() -> None:
    mapping = {"🦊 Jordan": "Alice"}
    deanon = StreamDeanonymizer(mapping)
    out = deanon.feed("Said 🦊") + deanon.feed(" Jordan here") + deanon.flush()
    assert out == "Said Alice here"


def test_short_real_long_pseudonym() -> None:
    mapping = {"Supercalifragilisticexpialidocious": "Mary"}
    deanon = StreamDeanonymizer(mapping)
    out: list[str] = []
    for i in range(0, len("Supercalifragilisticexpialidocious"), 3):
        out.append(deanon.feed("Supercalifragilisticexpialidocious"[i : i + 3]))
    out.append(deanon.feed(" and on"))
    out.append(deanon.flush())
    assert "".join(out) == "Mary and on"


def test_pseudonym_appears_inside_word_substring() -> None:
    """Substring matches happen. Consumers that want word-boundary semantics
    should insert surrounding spaces into the pseudonym itself."""
    mapping = {"cat": "dog"}
    deanon = StreamDeanonymizer(mapping)
    assert deanon.feed("category") + deanon.flush() == "dogegory"


def test_max_buffer_force_flush_still_substitutes_complete_matches() -> None:
    mapping = {"Alice": "Bob"}
    # Tiny buffer forces a flush while matches are still resolvable.
    deanon = StreamDeanonymizer(mapping, max_buffer=4)
    out = deanon.feed("xxxxxxxxxxxxAlicexxxxxxxxxxxx") + deanon.flush()
    assert "Alice" not in out
    assert "Bob" in out


def test_reset_clears_state() -> None:
    deanon = StreamDeanonymizer({"Alice": "Bob"})
    deanon.feed("Ali")
    deanon.reset()
    assert deanon.flush() == ""
    # After reset it should still work on a fresh stream.
    assert deanon.feed("Alice") == "Bob"
    assert deanon.flush() == ""


# ---- property-based: chunking invariance ----


def _word_strategy() -> st.SearchStrategy[str]:
    return st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=6)


def _unicode_word_strategy() -> st.SearchStrategy[str]:
    # Mix ASCII with multi-byte Latin-1 supplement + CJK Unified Ideographs so
    # the PASP trie is exercised under multi-codepoint keys and values.
    return st.text(
        alphabet=(
            "abcdefghijklmnopqrstuvwxyz"
            "àáâäåæçèéêëìíîïñòóôöøùúûüýÿ"
            "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"
            "一二三四五六七八九十百千万"
        ),
        min_size=1,
        max_size=6,
    )


@st.composite
def _mappings(draw: st.DrawFn) -> dict[str, str]:
    count = draw(st.integers(min_value=0, max_value=6))
    keys = draw(
        st.lists(_word_strategy(), min_size=count, max_size=count, unique=True)
    )
    result: dict[str, str] = {}
    for k in keys:
        v = draw(_word_strategy())
        result[k] = v
    return result


@st.composite
def _unicode_mappings(draw: st.DrawFn) -> dict[str, str]:
    count = draw(st.integers(min_value=0, max_value=5))
    keys = draw(
        st.lists(_unicode_word_strategy(), min_size=count, max_size=count, unique=True)
    )
    result: dict[str, str] = {}
    for k in keys:
        v = draw(_unicode_word_strategy())
        result[k] = v
    return result


@st.composite
def _text_with_pseudonyms(draw: st.DrawFn) -> tuple[str, dict[str, str]]:
    mapping = draw(_mappings())
    pieces_count = draw(st.integers(min_value=0, max_value=20))
    keys = list(mapping.keys())
    pieces: list[str] = []
    for _ in range(pieces_count):
        kind = draw(st.integers(min_value=0, max_value=2))
        if kind == 0:
            pieces.append(draw(st.text(alphabet="abcdef ., ", min_size=0, max_size=8)))
        elif kind == 1 and keys:
            pieces.append(draw(st.sampled_from(keys)))
        else:
            pieces.append(draw(st.text(min_size=0, max_size=4)))
    return "".join(pieces), mapping


@given(data=_text_with_pseudonyms(), seed=st.integers(0, 2**31 - 1))
@settings(max_examples=400, deadline=None)
def test_streaming_matches_batch_for_arbitrary_chunking(
    data: tuple[str, dict[str, str]], seed: int
) -> None:
    text, mapping = data
    import random

    rng = random.Random(seed)
    # Generate random cut points.
    cuts: list[int] = []
    n_cuts = rng.randint(0, min(len(text), 8))
    for _ in range(n_cuts):
        cuts.append(rng.randint(1, max(1, len(text))))
    cuts = sorted(set(cuts))
    expected = _one_shot(text, mapping)
    got = _chunked_stream(text, cuts, mapping)
    assert got == expected, (
        f"streaming diverged from batch\n"
        f"  text={text!r}\n  cuts={cuts}\n  map={mapping}\n"
        f"  expected={expected!r}\n  got={got!r}"
    )


@given(st.text(min_size=0, max_size=200))
@settings(max_examples=100, deadline=None)
def test_empty_mapping_is_identity(text: str) -> None:
    deanon = StreamDeanonymizer({})
    got: list[str] = []
    # Split at every code-point boundary to stress the no-op path.
    for ch in text:
        got.append(deanon.feed(ch))
    got.append(deanon.flush())
    assert "".join(got) == text


@given(data=_text_with_pseudonyms())
@settings(max_examples=200, deadline=None)
def test_char_by_char_matches_batch(data: tuple[str, dict[str, str]]) -> None:
    text, mapping = data
    deanon = StreamDeanonymizer(mapping)
    parts: list[str] = []
    for ch in text:
        parts.append(deanon.feed(ch))
    parts.append(deanon.flush())
    assert "".join(parts) == _one_shot(text, mapping)


@given(mapping=_unicode_mappings(), text=st.text(min_size=0, max_size=60))
@settings(max_examples=150, deadline=None)
def test_unicode_mapping_char_by_char_matches_batch(
    mapping: dict[str, str], text: str
) -> None:
    """Streaming-equivalence theorem holds for Unicode mapping keys too —
    accented Latin, Greek, and CJK characters must not corrupt the trie's
    per-codepoint walks."""
    deanon = StreamDeanonymizer(mapping)
    parts: list[str] = []
    for ch in text:
        parts.append(deanon.feed(ch))
    parts.append(deanon.flush())
    assert "".join(parts) == _one_shot(text, mapping)


# ---- substitute() correctness ----


def test_substitute_longest_match_wins() -> None:
    trie = build_trie({"ab": "X", "abc": "Y", "bc": "Z"})
    assert substitute("abc", trie) == "Y"
    assert substitute("abd", trie) == "Xd"
    assert substitute("xbcy", trie) == "xZy"


def test_substitute_handles_consecutive_matches() -> None:
    trie = build_trie({"a": "1", "b": "2"})
    assert substitute("ababab", trie) == "121212"


def test_substitute_empty_text() -> None:
    trie = build_trie({"a": "1"})
    assert substitute("", trie) == ""


@pytest.mark.parametrize(
    "mapping,text,expected",
    [
        ({}, "hello world", "hello world"),
        ({"cat": "dog"}, "cat and cat", "dog and dog"),
        ({"hello": "hi", "world": "earth"}, "hello world", "hi earth"),
        ({"a": "AA", "aa": "B"}, "aaa", "BAA"),  # longest-match at i=0, then "a"->AA
    ],
)
def test_substitute_table(
    mapping: dict[str, str], text: str, expected: str
) -> None:
    assert substitute(text, build_trie(mapping)) == expected


def test_trie_dunder_len() -> None:
    trie = build_trie({"a": "1", "b": "2"})
    assert len(trie) == 2
    trie.insert("a", "3")  # update, not new
    assert len(trie) == 2
    trie.insert("c", "4")
    assert len(trie) == 3


def test_max_buffer_validation() -> None:
    with pytest.raises(ValueError):
        StreamDeanonymizer({"a": "b"}, max_buffer=0)


def test_sentence_boundary_flushes_naturally() -> None:
    """With no live prefix after a punctuation, output streams out with no latency."""
    mapping = {"Alice": "Bob"}
    deanon = StreamDeanonymizer(mapping)
    # First sentence: no pseudonym. Emits immediately.
    first = deanon.feed("Hello world. ")
    assert first == "Hello world. "
    # Only the pseudonym gets buffered.
    assert deanon.feed("Alice left.") == "Bob left."
    assert deanon.flush() == ""


def test_regex_pattern_like_pseudonym() -> None:
    """Pseudonyms may contain regex special characters; trie is not regex-based."""
    mapping = {"[REDACTED]": "<secret>", "user+tag@ex.com": "a@b.com"}
    deanon = StreamDeanonymizer(mapping)
    out = deanon.feed("Subject [REDACTED] from user+tag@ex.com") + deanon.flush()
    # Make sure nothing escaped into regex land.
    assert re.search(r"\[REDACTED\]", out) is None
    assert "<secret>" in out
    assert "a@b.com" in out
