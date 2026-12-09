"""alfred_native.text from Python: normal forms, sentences, numbers and names."""

from __future__ import annotations

from alfred_native import Span, text


def test_texts_are_kept_canonical_and_compared_folded() -> None:
    assert text.nfc("e\N{COMBINING ACUTE ACCENT}") == "\N{LATIN SMALL LETTER E WITH ACUTE}"
    assert text.fold("Stra\N{LATIN SMALL LETTER SHARP S}e") == "strasse"
    assert text.fold("Caf\N{LATIN SMALL LETTER E WITH ACUTE}") == "cafe"
    assert text.fold("don\N{RIGHT SINGLE QUOTATION MARK}t") == "don't"


def test_sentences_numbers_and_names_count_code_points() -> None:
    sample = "\N{HOT BEVERAGE} Marie Curie won twice. It grew thirty-seven percent in 1903."
    assert [sample[span.begin : span.end] for span in text.sentences(sample)] == [
        "\N{HOT BEVERAGE} Marie Curie won twice.",
        "It grew thirty-seven percent in 1903.",
    ]
    assert [sample[span.begin : span.end] for span in text.names(sample)] == ["Marie Curie"]
    found = text.numbers(sample)
    assert [(number.value, number.percent, number.form) for number in found] == [
        (37.0, True, text.NumberForm.words),
        (1903.0, False, text.NumberForm.digits),
    ]
    assert found[0].span == Span(sample.index("thirty"), sample.index(" in 1903"))
