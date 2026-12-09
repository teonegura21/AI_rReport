"""A model's cited prose, checked against the evidence it cites.

Markers ("[S12]") are read by code, exactly: ``parse_cited``. Against the
evidence a sentence cites, code then verifies

* its quotations, verbatim, anchored by W3C selectors: ``quotations``,
  ``held_quotation``, ``quotation_parts``, ``match_quote``, ``quote_selector``;
* its numbers, by value and unit: ``unsupported_numbers``;
* its names, whole or by their last word: ``unsupported_names``.

Whether the evidence *supports* the sentence is a judgement, left to an
entailment model. The rules are the C++'s, stated in
native/src/grounding/include/rr/grounding/cited.hpp and checks.hpp.
"""

from __future__ import annotations

from alfred_native._native import (
    CLOSE_IDENTITY,
    HELD_QUOTATION_WORDS,
    BadMarker,
    Block,
    BlockKind,
    Citation,
    CitedText,
    CitingSentence,
    Marker,
    QuoteMatch,
    TextQuote,
    held_quotation,
    inline_code,
    match_quote,
    parse_cited,
    quotation_parts,
    quotations,
    quote_selector,
    unsupported_names,
    unsupported_numbers,
)

__all__ = [
    "CLOSE_IDENTITY",
    "HELD_QUOTATION_WORDS",
    "BadMarker",
    "Block",
    "BlockKind",
    "Citation",
    "CitedText",
    "CitingSentence",
    "Marker",
    "QuoteMatch",
    "TextQuote",
    "held_quotation",
    "inline_code",
    "match_quote",
    "parse_cited",
    "quotation_parts",
    "quotations",
    "quote_selector",
    "unsupported_names",
    "unsupported_numbers",
]
