// The citation-marker parser's fuzz target. The parser reads what models
// write, and so must hold up to anything (rr/grounding/cited.hpp). Each input
// is read under three syntaxes: the default (S, P, E), rReport's (A, which
// the old corpus cites), and every letter, under which most brackets are
// citations. For every input, under each:
//   * blocks are in order, apart and within the text; a block's sentences
//     lie within it, in order and apart; code has none;
//   * every marker reads exactly "[<letter><n>]" for its own citation, with a
//     letter of the syntax; it lies within its sentence, and the markers of a
//     sentence are in order and apart;
//   * bad markers lie within the text, each with a reason, and overlap no
//     marker;
//   * cited() lists every item a marker cites, each once, and nothing else;
//   * every span starts and ends on a code point boundary;
//   * parsing is deterministic, and without_markers() only removes.
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <set>
#include <string>
#include <string_view>
#include <vector>

#include <rr/core/short_id.hpp>
#include <rr/grounding/cited.hpp>
#include <rr/text/span.hpp>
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

// The syntaxes every input is read under.
std::array<CitationSyntax, 3> syntaxes() {
    return {CitationSyntax{}, CitationSyntax{.letters = "A"},
            CitationSyntax{.letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}};
}

// Whether `marker` is written "[", its letter, its number as short ids are
// written (rr/core/short_id.hpp), and "]", with a letter `syntax` cites.
bool written_as_cited(std::string_view markdown, const Marker& marker, const CitationSyntax& syntax) {
    const std::string_view written = text::text_of(markdown, marker.span);
    if (written.size() < 3 || written.front() != '[' || written.back() != ']') {
        return false;
    }
    const char letter = marker.citation.letter;
    return syntax.letters.find(letter) != std::string::npos &&
           short_id_number(letter, written.substr(1, written.size() - 2)) == marker.citation.number;
}

// The blocks, sentences and markers; the markers' citations and spans are
// gathered for the checks after.
void check_blocks(std::string_view markdown, const std::vector<bool>& boundary, const CitationSyntax& syntax,
                  const CitedText& parsed, std::vector<text::Span>& markers, std::set<Citation>& citations) {
    std::size_t previous_block_end = 0;
    for (const Block& block : parsed.blocks) {
        require(block.span.begin >= previous_block_end && block.span.begin <= block.span.end &&
                    block.span.end <= markdown.size(),
                "blocks are in order, apart and within the text");
        require(block.kind != BlockKind::code || block.sentences.empty(), "code holds no sentences");
        require(on_boundaries(boundary, block.span), "every span starts and ends on a code point boundary");
        previous_block_end = block.span.end;
        std::size_t previous_sentence_end = block.span.begin;
        for (const CitingSentence& sentence : block.sentences) {
            require(sentence.span.begin >= previous_sentence_end && sentence.span.begin < sentence.span.end &&
                        sentence.span.end <= block.span.end,
                    "a block's sentences are within it, in order and apart");
            require(on_boundaries(boundary, sentence.span),
                    "every span starts and ends on a code point boundary");
            previous_sentence_end = sentence.span.end;
            std::size_t previous_marker_end = sentence.span.begin;
            for (const Marker& marker : sentence.markers) {
                require(marker.span.begin >= previous_marker_end && marker.span.end <= sentence.span.end,
                        "markers are within their sentence, in order and apart");
                require(
                    written_as_cited(markdown, marker, syntax),
                    "a marker reads exactly [<letter><n>] for its own citation, with a letter of the syntax");
                require(on_boundaries(boundary, marker.span),
                        "every span starts and ends on a code point boundary");
                previous_marker_end = marker.span.end;
                markers.push_back(marker.span);
                citations.insert(marker.citation);
            }
        }
    }
}

void check_bad_markers(std::string_view markdown, const std::vector<bool>& boundary, const CitedText& parsed,
                       const std::vector<text::Span>& markers) {
    for (const BadMarker& bad : parsed.bad_markers) {
        require(bad.span.begin < bad.span.end && bad.span.end <= markdown.size() && !bad.reason.empty(),
                "a bad marker is within the text, with a reason");
        require(on_boundaries(boundary, bad.span), "every span starts and ends on a code point boundary");
        for (const text::Span& marker : markers) {
            require(bad.span.end <= marker.begin || marker.end <= bad.span.begin,
                    "a bad marker overlaps no marker");
        }
    }
}

void check(std::string_view markdown, const std::vector<bool>& boundary, const CitationSyntax& syntax) {
    const CitedText parsed = parse_cited(markdown, syntax);
    std::vector<text::Span> markers;
    std::set<Citation> citations;
    check_blocks(markdown, boundary, syntax, parsed, markers, citations);
    check_bad_markers(markdown, boundary, parsed, markers);

    const std::vector<Citation> cited = parsed.cited();
    require(cited.size() == citations.size() && std::set<Citation>(cited.begin(), cited.end()) == citations,
            "cited() lists every item a marker cites, each once, and nothing else");
    require(parse_cited(markdown, syntax) == parsed, "parsing is deterministic");
    const std::string seen =
        without_markers(markdown, parsed, text::Span{.begin = 0, .end = markdown.size()});
    require(seen.size() <= markdown.size(), "without_markers() only removes");
}

}  // namespace
}  // namespace rr::grounding

// libFuzzer's entry point: its name is libFuzzer's.
extern "C" int LLVMFuzzerTestOneInput(  // NOLINT(readability-identifier-naming)
    const std::uint8_t* data, std::size_t size) {
    const std::string_view markdown{reinterpret_cast<const char*>(data), size};
    const std::vector<bool> boundary = rr::grounding::boundaries_of(markdown);
    for (const rr::grounding::CitationSyntax& syntax : rr::grounding::syntaxes()) {
        rr::grounding::check(markdown, boundary, syntax);
    }
    return 0;
}
