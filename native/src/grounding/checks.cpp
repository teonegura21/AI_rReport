#include <rr/grounding/checks.hpp>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <rr/core/assert.hpp>
#include <rr/grounding/cited.hpp>
#include <rr/text/align.hpp>
#include <rr/text/entities.hpp>
#include <rr/text/numbers.hpp>
#include <rr/text/span.hpp>
#include <rr/text/tokens.hpp>
#include <rr/text/unicode.hpp>

namespace rr::grounding {

namespace {

using text::Span;

// The most bytes UTF-8 spends on one code point.
constexpr std::size_t kMaxCodePointBytes = 4;

// The ellipses that mark words left out of a quotation. Their order is no
// rule: the scan meets a bracketed one at its "[", where no other matches, so
// "[…]" is cut whole, never as "[", "…" and "]".
constexpr std::array<std::string_view, 4> kEllipses{"[\u2026]", "[...]", "\u2026", "..."};

// The length of the ellipsis `text` starts with: 0 when it starts with none.
std::size_t ellipsis_at(std::string_view text) noexcept {
    for (const std::string_view ellipsis : kEllipses) {
        if (text.starts_with(ellipsis)) {
            return ellipsis.size();
        }
    }
    return 0;
}

// Whether `code_point` belongs to a word: a letter, a mark or a digit. A
// straight quote mark after one is an inch mark (13"), not an opening.
bool in_a_word(char32_t code_point) noexcept {
    const text::CharClass kind = text::classify(code_point);
    return kind == text::CharClass::letter || kind == text::CharClass::mark || kind == text::CharClass::digit;
}

// The bytes `count` code points take at most, saturating rather than wrapping
// for a context too large to mean anything but "all of it".
std::size_t most_bytes_of(std::size_t count) noexcept {
    constexpr std::size_t kLargest = std::numeric_limits<std::size_t>::max();
    return count > kLargest / kMaxCodePointBytes ? kLargest : count * kMaxCodePointBytes;
}

// "one", in words, and nothing more: as often a pronoun ("no one", "the one
// who…") as a count, so a sentence's is not held.
bool bare_one(const text::NumberMention& number) noexcept {
    return number.form == text::NumberForm::words && text::same_value(number.value, 1.0) && !number.ordinal &&
           !number.percent;
}

// Whether `said`, a text of the evidence, names `name`: mentions it whole, or
// by `last`, its last word, which is empty for a name of one word.
bool names(std::string_view said, std::string_view name, std::string_view last) {
    return !text::mentions(said, name).empty() || (!last.empty() && !text::mentions(said, last).empty());
}

}  // namespace

std::vector<Span> quotations(std::string_view markdown, Span within) {
    enum class Open : std::uint8_t {
        none,
        curly,
        straight,
    };
    const std::vector<Span> code = inline_code(markdown, within);  // asserts that `within` is of the markdown
    auto next_code = code.begin();
    std::vector<Span> found;
    Open open = Open::none;
    std::size_t start = 0;
    char32_t before = U' ';  // where `within` begins, a quotation may open
    for (const text::CodePoint& point : text::code_points(text::text_of(markdown, within))) {
        const std::size_t at = within.begin + point.begin;
        const char32_t previous = std::exchange(before, point.value);
        while (next_code != code.end() && next_code->end <= at) {
            ++next_code;
        }
        if (next_code != code.end() && next_code->begin <= at) {
            continue;  // a quote mark in code is code
        }
        if (point.value == U'\u201C' && open == Open::none) {
            open = Open::curly;
            start = within.begin + point.end;
        } else if ((point.value == U'\u201D' && open == Open::curly) ||
                   (point.value == U'"' && open == Open::straight)) {
            found.push_back(Span{.begin = start, .end = at});
            open = Open::none;
        } else if (point.value == U'"' && open == Open::none && !in_a_word(previous)) {
            open = Open::straight;
            start = within.begin + point.end;
        }
    }
    return found;  // a quotation still open here was never closed: it is none
}

bool held_quotation(std::string_view quoted) {
    return text::terms(quoted).size() >= kHeldQuotationWords;
}

std::vector<std::string> quotation_parts(std::string_view quoted) {
    std::vector<std::string> parts;
    std::size_t part = 0;  // where the part being read begins
    std::size_t at = 0;
    // Byte by byte is safe: an ellipsis starts with "[", "." or the lead byte
    // of "…", none of which can sit inside another code point's bytes.
    while (at < quoted.size()) {
        const std::size_t ellipsis = ellipsis_at(quoted.substr(at));
        if (ellipsis == 0) {
            ++at;
            continue;
        }
        parts.emplace_back(quoted.substr(part, at - part));
        at += ellipsis;
        part = at;
    }
    parts.emplace_back(quoted.substr(part));
    return parts;
}

TextQuote quote_selector(std::string_view text, Span span, std::size_t context) {
    const bool within = span.begin <= span.end && span.end <= text.size();
    RR_ASSERT(within, "the span is of the text");
    // The `context` code points either side of the span lie within
    // most_bytes_of(context) bytes of it, so only those windows are decoded.
    // A window that starts inside a code point reads that code point's tail as
    // stray bytes, all of them before the code points kept.
    const std::size_t window = most_bytes_of(context);

    const std::size_t from = span.begin - std::min(span.begin, window);
    const std::vector<text::CodePoint> before = text::code_points(text.substr(from, span.begin - from));
    const std::size_t kept_before = std::min(context, before.size());
    const std::size_t prefix =
        kept_before == 0 ? span.begin : from + before[before.size() - kept_before].begin;

    const std::vector<text::CodePoint> after = text::code_points(text.substr(span.end, window));
    const std::size_t kept_after = std::min(context, after.size());
    const std::size_t suffix = kept_after == 0 ? span.end : span.end + after[kept_after - 1].end;

    return TextQuote{
        .exact = std::string{text::text_of(text, span)},
        .prefix = std::string{text.substr(prefix, span.begin - prefix)},
        .suffix = std::string{text.substr(span.end, suffix - span.end)},
    };
}

bool QuoteMatch::close() const noexcept {
    return !source.empty() && identity >= kCloseIdentity;
}

QuoteMatch match_quote(std::string_view quote, std::string_view source, std::size_t context) {
    const text::Alignment alignment = text::align(quote, source);
    QuoteMatch match{.verbatim = alignment.verbatim(), .identity = alignment.identity()};
    if (alignment.score > 0) {  // something aligned; a zero score leaves every span empty
        match.source = alignment.text;
        match.selector = quote_selector(source, alignment.text, context);
    }
    return match;
}

std::vector<text::NumberMention> unsupported_numbers(std::string_view sentence,
                                                     std::span<const std::string_view> evidence) {
    // Every number of the evidence counts, its bare "one"s too: see the header.
    std::vector<text::NumberMention> stated;
    for (const std::string_view said : evidence) {
        const std::vector<text::NumberMention> numbers = text::numbers(said);
        stated.insert(stated.end(), numbers.begin(), numbers.end());
    }
    std::vector<text::NumberMention> unsupported = text::numbers(sentence);
    std::erase_if(unsupported, [&](const text::NumberMention& number) {
        return bare_one(number) || std::ranges::any_of(stated, [&](const text::NumberMention& in_evidence) {
                   return text::same_number(in_evidence, number);
               });
    });
    return unsupported;
}

std::vector<Span> unsupported_names(std::string_view sentence, std::span<const std::string_view> evidence) {
    std::vector<Span> unsupported = text::names(sentence);
    std::erase_if(unsupported, [&](const Span& span) {
        const std::string_view name = text::text_of(sentence, span);
        const std::vector<text::Term> words = text::terms(name);
        const std::string_view last =
            words.size() > 1 ? text::text_of(name, words.back().span) : std::string_view{};
        return std::ranges::any_of(evidence, [&](std::string_view said) { return names(said, name, last); });
    });
    return unsupported;
}

}  // namespace rr::grounding
