// rr/grounding/checks.hpp — what code can verify of a cited sentence.
//
// Why this exists
//   A model's cited answer can be wrong in ways the model cannot be trusted to
//   notice: a quotation softened or stitched from two places, a number no
//   evidence states, a name the evidence never mentions. Code checks those,
//   exactly, against the evidence the sentence cites (rr/grounding/cited.hpp).
//   Whether the evidence *supports* the sentence is a judgement, left to an
//   entailment model; these are the parts that need no judgement.
//
// What the checks hold texts to (rReport's Fidelity Ledger rules, kept)
//   * Numbers by value: "37%" is "thirty-seven percent" (rr/text/numbers.hpp).
//     A bare "one", in words, is not held: it is as often a pronoun as a count.
//     The evidence's "one" still supports a "1": rReport dropped it there too,
//     which was harmless while articles kept the transcript's words, and is
//     not now that answers paraphrase ("one study" is "1 study").
//   * Names folded ("Curie" is "curie"), kept when the evidence gives the name
//     whole or, for a name of several words, by its last word ("Curie" for
//     "Marie Curie") (rr/text/entities.hpp).
//   * Quotes aligned word for word, punctuation, case and accents aside
//     (rr/text/align.hpp). A quotation is what stands between double quotes,
//     curly or straight. A quote mark in inline code is code, a straight one
//     after a letter or a digit is an inch mark (13"), and one never closed
//     opens nothing. A quotation of fewer than three terms (words or numbers)
//     is a name, a title or a term, and is not held. An ellipsis ("…", "...",
//     "[…]", "[...]") marks words left out, so each part of a quotation is
//     held on its own.
//
// Where a quote is: W3C selectors
//   A matched quote is anchored as the W3C Web Annotation model anchors text
//   (https://www.w3.org/TR/annotation-model/#text-quote-selector): the
//   source's exact words, with up to `context` code points before and after
//   them, which find the place again if the text around it shifts. Its
//   position is the span, in bytes here; the Python binding gives code points,
//   and the API gives the browser UTF-16 units.
//
// Thread-safety: pure functions.
#pragma once

#include <cstddef>
#include <span>
#include <string>
#include <string_view>
#include <vector>

#include <rr/text/numbers.hpp>
#include <rr/text/span.hpp>

namespace rr::grounding {

// A quotation of fewer words than this is a name, a title or a term.
inline constexpr std::size_t kHeldQuotationWords = 3;

// The quotations in `within`, a span of `markdown`: the spans between their
// quote marks, in order (see the header comment). `within` is a block or a
// sentence of the text: a quotation never runs across blocks, and one may
// open where `within` begins, whatever comes before it.
[[nodiscard]] std::vector<text::Span> quotations(std::string_view markdown, text::Span within);

// Whether `quoted`, a quotation's text without its markers, is held: it has
// kHeldQuotationWords terms or more (rr/text/tokens.hpp).
[[nodiscard]] bool held_quotation(std::string_view quoted);

// The parts of `quoted`, cut where an ellipsis marks words left out. Every
// part is returned, empty ones too, so that a caller can tell "a … b" from "a b".
[[nodiscard]] std::vector<std::string> quotation_parts(std::string_view quoted);

// The W3C TextQuoteSelector of a place in a text.
struct TextQuote {
    std::string exact{};   // the text's own words at the place
    std::string prefix{};  // up to `context` code points before them
    std::string suffix{};  // up to `context` code points after them

    friend bool operator==(const TextQuote&, const TextQuote&) = default;
};

// The selector of `span`, a span of `text` whose ends are code point
// boundaries (as every span this library gives is), with up to `context` code
// points either side. Only the code points near the span are read, however
// long the text.
[[nodiscard]] TextQuote quote_selector(std::string_view text, text::Span span, std::size_t context = 32);

// The share of a quote's terms that must match for the source's words there
// to be offered as the fix.
inline constexpr double kCloseIdentity = 0.5;

// Where a quote is in a source, and how faithfully.
struct QuoteMatch {
    bool verbatim = false;  // every term of the quote, in order, with no edit: the source says it
    double identity = 0.0;  // the share of the quote's terms matched
    text::Span source{};    // the bytes of the source it aligned to; empty when nothing did
    TextQuote selector{};   // the source's words there, in context; empty when nothing aligned

    // Whether the source's own words at the alignment are close enough to the
    // quote to offer as the fix when it is not verbatim: something aligned,
    // and at least kCloseIdentity of the quote's terms matched. Else nothing
    // in the source is close enough to name.
    [[nodiscard]] bool close() const noexcept;

    friend bool operator==(const QuoteMatch&, const QuoteMatch&) = default;
};

// Where `quote` is closest in `source` (rr/text/align.hpp), and its selector.
// A quote without terms, punctuation alone, matches nothing.
[[nodiscard]] QuoteMatch match_quote(std::string_view quote, std::string_view source,
                                     std::size_t context = 32);

// The numbers `sentence` states that no text of `evidence` states, by value
// and unit, in order. A bare "one" is not held.
[[nodiscard]] std::vector<text::NumberMention> unsupported_numbers(
    std::string_view sentence, std::span<const std::string_view> evidence);

// The names `sentence` gives that no text of `evidence` mentions, whole or by
// its last word, in order.
[[nodiscard]] std::vector<text::Span> unsupported_names(std::string_view sentence,
                                                        std::span<const std::string_view> evidence);

}  // namespace rr::grounding
