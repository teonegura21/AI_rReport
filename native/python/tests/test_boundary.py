"""The rules of the boundary, in native/python/alfred_native.cpp.

Spans are in code points, arguments are checked before the C++ sees them,
errors are typed, and the GIL is released.
"""

from __future__ import annotations

import pickle
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred_native import Error, Span, grounding, text

# The boundary's own test hook (alfred_native.cpp, bind_errors): private on purpose.
from alfred_native._native import _raise_error  # pyright: ignore[reportPrivateUsage]

OPEN = "\N{LEFT DOUBLE QUOTATION MARK}"
CLOSE = "\N{RIGHT DOUBLE QUOTATION MARK}"
MARKER = re.compile(r"\[[SPE][1-9][0-9]{0,8}\]")

# Pieces of what models write and cite, with code points of every UTF-8 width
# and a combining mark among them: a span counted in bytes cannot survive them.
PIECES = [
    " ",
    "\n",
    "\n\n",
    "# ",
    "- ",
    "> ",
    "```\n",
    "`",
    "Water boils",
    "Marie Curie",
    "NASA",
    "they said",
    "[S12]",
    "[P3]",
    "[E1]",
    "[S0]",
    "[s4]",
    "[S41, P3]",
    "[S12",
    "]",
    "[Applause]",
    OPEN,
    CLOSE,
    '"',
    "\N{HORIZONTAL ELLIPSIS}",
    "...",
    "37%",
    "one",
    "1.5 million",
    "first",
    "caf\N{LATIN SMALL LETTER E WITH ACUTE}",
    "e\N{COMBINING ACUTE ACCENT}",
    "\N{SLIGHTLY SMILING FACE}",
    "\N{CJK UNIFIED IDEOGRAPH-4E2D}\N{CJK UNIFIED IDEOGRAPH-6587}",
    "\N{HOT BEVERAGE}",
]

texts = st.lists(st.one_of(st.sampled_from(PIECES), st.text(max_size=3)), max_size=40).map("".join)


def spans_of(cited: grounding.CitedText) -> list[Span]:
    found = [bad.span for bad in cited.bad_markers]
    for block in cited.blocks:
        found.append(block.span)
        for sentence in block.sentences:
            found.append(sentence.span)
            found.extend(marker.span for marker in sentence.markers)
    return found


@given(texts)
def test_every_span_of_a_parse_is_of_the_text(markdown: str) -> None:
    cited = grounding.parse_cited(markdown)
    for span in spans_of(cited):
        assert 0 <= span.begin <= span.end <= len(markdown)
    for block in cited.blocks:
        for sentence in block.sentences:
            for marker in sentence.markers:
                written = markdown[marker.span.begin : marker.span.end]
                assert MARKER.fullmatch(written)
                assert written == f"[{marker.citation}]"


@given(texts)
def test_a_quotation_lies_between_its_quote_marks(markdown: str) -> None:
    for span in grounding.quotations(markdown):
        assert markdown[span.begin - 1] in (OPEN, '"')
        assert markdown[span.end] in (CLOSE, '"')


@given(texts, st.integers(min_value=0, max_value=6))
def test_a_selector_counts_its_context_in_code_points(markdown: str, context: int) -> None:
    for span in grounding.quotations(markdown):
        selector = grounding.quote_selector(markdown, span, context)
        assert selector.exact == markdown[span.begin : span.end]
        assert len(selector.prefix) == min(context, span.begin)
        assert len(selector.suffix) == min(context, len(markdown) - span.end)
        assert markdown[span.begin - len(selector.prefix) : span.begin] == selector.prefix
        assert markdown[span.end : span.end + len(selector.suffix)] == selector.suffix


@given(texts)
def test_a_quotation_is_found_verbatim_in_its_own_text(markdown: str) -> None:
    for span in grounding.quotations(markdown):
        match = grounding.match_quote(markdown[span.begin : span.end], markdown)
        assert match.identity in (0.0, 1.0), "all of its terms, or it has none"
        assert match.verbatim == (match.identity == 1.0)
        if match.verbatim:
            assert markdown[match.source.begin : match.source.end] == match.selector.exact


@given(texts)
def test_a_text_supports_its_own_numbers_and_names(markdown: str) -> None:
    assert grounding.unsupported_numbers(markdown, [markdown]) == []
    assert grounding.unsupported_names(markdown, [markdown]) == []
    assert grounding.unsupported_names(markdown, []) == text.names(markdown)
    for span in [*text.sentences(markdown), *text.names(markdown), *(n.span for n in text.numbers(markdown))]:
        assert 0 <= span.begin < span.end <= len(markdown)


def test_a_syntax_cites_uppercase_letters_each_once() -> None:
    for letters in ("", "s", "SS", "S1"):
        with pytest.raises(ValueError, match="uppercase ASCII letters"):
            grounding.parse_cited("x", letters)


def test_a_span_is_of_the_text() -> None:
    with pytest.raises(ValueError, match=r"the span \[2, 5\) is not of a text of 3 code points"):
        grounding.quote_selector("abc", Span(2, 5))
    with pytest.raises(ValueError, match="cannot end before it begins"):
        Span(3, 1)
    with pytest.raises(ValueError, match=r"the span \[0, 4\) is not of a text of 3 code points"):
        grounding.quotations("abc", Span(0, 4))
    with pytest.raises(ValueError, match=r"the span \[1, 9\) is not of a text of 3 code points"):
        grounding.parse_cited("abc").without_markers(Span(1, 9))


def test_a_context_is_a_count() -> None:
    with pytest.raises(TypeError):
        grounding.quote_selector("abc", Span(0, 1), -1)


def test_a_str_that_utf8_cannot_hold_is_refused() -> None:
    lone_surrogate = chr(0xD800)
    with pytest.raises(TypeError, match="incompatible function arguments"):
        grounding.parse_cited(f"a{lone_surrogate}b")


def test_a_native_error_carries_its_class_and_pickles_whole() -> None:
    with pytest.raises(Error) as raised:
        _raise_error("invalid_argument", "the config file is empty")
    assert raised.value.code == "invalid_argument"
    assert str(raised.value).startswith("invalid_argument: the config file is empty")
    copy = pickle.loads(pickle.dumps(raised.value))  # noqa: S301 - our own bytes, made on this line
    assert (copy.code, str(copy)) == (raised.value.code, str(raised.value))
    with pytest.raises(ValueError, match="no error class"):
        _raise_error("no_such_class", "x")


def test_threads_check_in_parallel_and_agree() -> None:
    sources = [f'In {year}, growth was {year % 50}% and Marie Curie said "we will see".' for year in range(1900, 2100)]

    def anchor(source: str) -> Span:
        return grounding.match_quote("we will see", source).source

    expected = [anchor(source) for source in sources]
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = list(pool.map(anchor, sources))
    assert found == expected
