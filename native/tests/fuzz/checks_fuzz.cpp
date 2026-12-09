// The grounding checks' fuzz target (rr/grounding/checks.hpp). What a model
// quotes, and the evidence it quotes, can be any text. For every input:
//   * quotations are in order, apart and within the text, and start and end
//     on code point boundaries;
//   * a quotation's parts are cut from it: never more than its bytes;
//   * the selector of a quotation is the text itself around it: its exact
//     words, and before and after them as many code points as asked, fewer
//     only where the text ends;
//   * a quotation is found verbatim in the text it was taken from;
//   * a text states its own numbers and mentions its own names, and, with no
//     evidence at all, none of its names is mentioned.
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <span>
#include <string>
#include <string_view>
#include <vector>

#include <rr/grounding/checks.hpp>
#include <rr/text/entities.hpp>
#include <rr/text/span.hpp>
#include <rr/text/tokens.hpp>
#include <rr/text/unicode.hpp>

namespace rr::grounding {
namespace {

void require(bool holds, const char* invariant) {
    if (!holds) {
        (void)std::fprintf(stderr, "broken invariant: %s\n", invariant);
        std::abort();
    }
}

// Whether each byte offset of `text` is a code point boundary, as
// code_points() reads it. Python counts code points, so a span crossing to it
// must start and end on one.
std::vector<bool> boundaries_of(std::string_view text) {
    std::vector<bool> boundary(text.size() + 1, false);
    for (const text::CodePoint& point : text::code_points(text)) {
        boundary[point.begin] = true;
    }
    boundary[text.size()] = true;
    return boundary;
}

bool on_boundaries(const std::vector<bool>& boundary, text::Span span) {
    return span.begin < boundary.size() && span.end < boundary.size() && boundary[span.begin] &&
           boundary[span.end];
}

void check_parts(std::string_view quoted) {
    std::size_t kept = 0;
    const std::vector<std::string> parts = quotation_parts(quoted);
    for (const std::string& part : parts) {
        kept += part.size();
    }
    require(!parts.empty() && kept <= quoted.size(), "a quotation's parts are cut from it");
}

// `span` ends on code point boundaries, as a quotation's does, so its
// context, read alone, has the code points the whole text has there.
void check_selectors(std::string_view markdown, text::Span span) {
    constexpr std::array<std::size_t, 4> kContexts{0, 1, 4, 32};
    for (const std::size_t context : kContexts) {
        const TextQuote selector = quote_selector(markdown, span, context);
        require(selector.exact == text::text_of(markdown, span), "a selector's exact words are the span's");
        require(selector.prefix.size() <= span.begin &&
                    markdown.substr(span.begin - selector.prefix.size(), selector.prefix.size()) ==
                        selector.prefix,
                "a selector's prefix is what comes before the span");
        require(markdown.substr(span.end, selector.suffix.size()) == selector.suffix,
                "a selector's suffix is what comes after the span");
        const std::size_t before = text::code_points(selector.prefix).size();
        const std::size_t after = text::code_points(selector.suffix).size();
        require(before == context || (before < context && selector.prefix.size() == span.begin),
                "a prefix has as many code points as asked, fewer only at the text's start");
        require(after == context || (after < context && span.end + selector.suffix.size() == markdown.size()),
                "a suffix has as many code points as asked, fewer only at the text's end");
    }
}

void check_quotations(std::string_view markdown) {
    const std::vector<bool> boundary = boundaries_of(markdown);
    std::size_t previous_end = 0;
    for (const text::Span& quotation : quotations(markdown, text::Span{.begin = 0, .end = markdown.size()})) {
        require(quotation.begin >= previous_end && quotation.begin <= quotation.end &&
                    quotation.end <= markdown.size(),
                "quotations are in order, apart and within the text");
        require(on_boundaries(boundary, quotation), "quotations start and end on code point boundaries");
        previous_end = quotation.end;
        const std::string_view quoted = text::text_of(markdown, quotation);
        check_parts(quoted);
        check_selectors(markdown, quotation);
        if (!text::terms(quoted).empty()) {
            const QuoteMatch match = match_quote(quoted, markdown);
            require(match.verbatim && match.close(),
                    "a quotation is found verbatim in the text it was taken from");
        }
    }
}

void check_self_support(std::string_view markdown) {
    const std::array<std::string_view, 1> itself{markdown};
    require(unsupported_numbers(markdown, itself).empty(), "a text states its own numbers");
    require(unsupported_names(markdown, itself).empty(), "a text mentions its own names");
    require(unsupported_names(markdown, std::span<const std::string_view>{}) == text::names(markdown),
            "with no evidence, none of a text's names is mentioned");
}

}  // namespace
}  // namespace rr::grounding

// libFuzzer's entry point: its name is libFuzzer's.
extern "C" int LLVMFuzzerTestOneInput(  // NOLINT(readability-identifier-naming)
    const std::uint8_t* data, std::size_t size) {
    const std::string_view markdown{reinterpret_cast<const char*>(data), size};
    rr::grounding::check_quotations(markdown);
    rr::grounding::check_self_support(markdown);
    return 0;
}
