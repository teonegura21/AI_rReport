"""alfred_native.grounding from Python: the C++'s rules, as Alfred calls them.

The rules are tested in C++ (native/tests/unit/grounding); these tests check
that each arrives whole, in code points.
"""

from __future__ import annotations

import pytest

from alfred_native import Span, grounding

SAID = "She said that growth is not the goal, and left."


def test_markers_cite_items_by_letter_and_number() -> None:
    cited = grounding.parse_cited("He hedges [S42]. Data first [S41][P3].")
    assert [str(citation) for citation in cited.cited()] == ["S42", "S41", "P3"]
    first = cited.cited()[0]
    assert (first.letter, first.number) == ("S", 42)
    assert grounding.Citation is type(first)
    sentence = cited.blocks[0].sentences[1]
    assert cited.markdown[sentence.span.begin : sentence.span.end] == "Data first [S41][P3]."
    assert cited.without_markers(sentence.span) == "Data first."


def test_spans_count_code_points_not_bytes() -> None:
    markdown = "\N{SLIGHTLY SMILING FACE} Water boils [S12]."
    marker = grounding.parse_cited(markdown).blocks[0].sentences[0].markers[0]
    assert marker.span == Span(14, 19), "in bytes, it would be [17, 22)"
    assert markdown[marker.span.begin : marker.span.end] == "[S12]"


def test_a_bad_marker_says_what_to_write() -> None:
    cited = grounding.parse_cited("one [S41, P3] two [s7]")
    assert [bad.reason for bad in cited.bad_markers] == ["one id per marker: [S41][P3]", "write it [S7]"]
    assert [cited.markdown[bad.span.begin : bad.span.end] for bad in cited.bad_markers] == ["[S41, P3]", "[s7]"]


def test_the_caller_chooses_the_letters() -> None:
    cited = grounding.parse_cited("Boils [A12]. Melts [S3].", letters="A")
    assert [str(citation) for citation in cited.cited()] == ["A12"]


def test_blocks_are_markdowns() -> None:
    cited = grounding.parse_cited("# Title [S1]\n\n- an item [S2]\n\n```\ncode [S3]\n```\n")
    assert [block.kind for block in cited.blocks] == [
        grounding.BlockKind.heading,
        grounding.BlockKind.list_item,
        grounding.BlockKind.code,
    ]
    assert cited.blocks[2].sentences == []


def test_quotations_are_found_cut_and_held() -> None:
    markdown = (
        "She said \N{LEFT DOUBLE QUOTATION MARK}we grow \N{HORIZONTAL ELLIPSIS} then we stop"
        "\N{RIGHT DOUBLE QUOTATION MARK}."
    )
    (span,) = grounding.quotations(markdown)
    quoted = markdown[span.begin : span.end]
    assert grounding.held_quotation(quoted)
    assert grounding.quotation_parts(quoted) == ["we grow ", " then we stop"]
    assert not grounding.held_quotation("the goal"), "a name, a title or a term"
    assert grounding.HELD_QUOTATION_WORDS == 3


def test_a_quote_is_matched_and_anchored() -> None:
    match = grounding.match_quote("growth is never the goal", SAID)
    assert not match.verbatim
    assert match.identity == pytest.approx(0.8)
    assert match.close()
    assert SAID[match.source.begin : match.source.end] == "growth is not the goal"
    assert match.selector == grounding.quote_selector(SAID, match.source)
    assert match.selector.prefix == "She said that "
    assert grounding.CLOSE_IDENTITY == 0.5


def test_numbers_and_names_are_held_to_the_evidence() -> None:
    numbers = grounding.unsupported_numbers("Growth was 38% in 2021.", ["It grew thirty-seven percent in 2021."])
    assert [(number.value, number.percent) for number in numbers] == [(38.0, True)]
    assert grounding.unsupported_numbers("Only 1 study found it.", ["Only one study found it."]) == []
    sentence = "They say Einstein and Bohr met Planck."
    names = grounding.unsupported_names(sentence, ["Bohr was there."])
    assert [sentence[span.begin : span.end] for span in names] == ["Einstein", "Planck"]
