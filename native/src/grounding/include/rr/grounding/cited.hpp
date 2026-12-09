// rr/grounding/cited.hpp — a model's cited prose: its sentences, and what each cites.
//
// Why this exists
//   Alfred's answers, digests and dossiers are written by models as Markdown
//   prose in which each factual sentence ends with markers naming the evidence
//   it was given: the items of its context pack, such as segments S1…,
//   propositions P1… and entities E1…:
//       She argues the opposite: "growth is not the goal" [S12]. Two studies
//       agree [S3][P7].
//   Through markers, every sentence traces back to its evidence, and code can
//   check each one against it (rr/grounding/checks.hpp). So markers are read by
//   code, exactly, and never by a model. (rReport read its articles' [A#]
//   markers this way, its ADR-0006; this is that parser, for any letters.)
//
// Markers
//   * A marker is "[", one of the syntax's letters, a number from 1 without
//     leading zeros, and "]": "[S12]". A sentence citing several items writes
//     several markers: "[S3][P7]".
//   * A citation that is no marker is a bad marker, reported with what to
//     write instead, which the repair message quotes (examples with S and P):
//         "[S41, S43]", "[S41, P3]"        one id per marker: "[S41][S43]", "[S41][P3]"
//         "[S41-S43]", "[S41 to 43]"       one id per marker, a range too: "[S41]…[S43]"
//         "[s41]", "[ S41 ]", "[S 41]", "[S041]"   "[S41]"
//         "[S0]"                           ids are numbered from 1: "[S1]" is the first
//         "[S]", "[S#]"                    the number is missing
//         "[S41 above]"                    a marker holds one id only: "[S41]"
//         "[S41" (unclosed)                close it with "]"
//     A bracket is a citation when what it holds starts with one of the
//     syntax's letters, in either case, and a digit, spaces allowed between;
//     or is one of the letters in uppercase alone, or before "#". Anything else
//     is text: "[Applause]", "[1]", "[see above]", "[s]", and letters the
//     syntax does not cite ("[V3]" when only S, P and E are cited).
//   * Code is not prose: in fenced code blocks and `inline code`, nothing is a
//     marker. "\[" is a bracket written as text.
//   * A marker belongs to the sentence it is in. One written after the
//     sentence's terminator ("… at sea level. [S12]") belongs to that sentence
//     still: a sentence of markers alone joins the one before it.
//
// Blocks
//   The text is cut into blocks, as Markdown is: headings ("# …"), paragraphs,
//   list items ("- …", "1. …"), block quotes ("> …"), and fenced code ("```"),
//   which runs to the end if never closed. Blank lines separate blocks. Every
//   block but code is cut into sentences (rr/text/sentences.hpp), so a block
//   quote's sentence may hold the ">" of its next line.
//
// Thread-safety: pure functions.
#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include <rr/text/span.hpp>

namespace rr::grounding {

// What a marker cites: the letter of the kind of item, and its number ("S12").
struct Citation {
    char letter = 'S';         // one of the syntax's letters
    std::uint32_t number = 1;  // 1 to kShortIdMax (rr/core/short_id.hpp)

    // "S12".
    [[nodiscard]] std::string str() const;

    friend constexpr auto operator<=>(const Citation&, const Citation&) = default;
};

// The letters a text may cite. They must be uppercase ASCII letters, each
// written once, and there must be at least one.
struct CitationSyntax {
    std::string letters = "SPE";  // segments, propositions, entities: a context pack's items
};

// Whether `syntax` satisfies its comment. parse_cited() asserts it; a caller
// holding letters from elsewhere (a config, Python) checks them here first.
[[nodiscard]] bool well_formed(const CitationSyntax& syntax) noexcept;

struct Marker {
    Citation citation;
    text::Span span{};  // "[S41]" in the text

    friend bool operator==(const Marker&, const Marker&) = default;
};

struct BadMarker {
    text::Span span{};     // what was written
    std::string reason{};  // what is wrong, and what to write instead

    friend bool operator==(const BadMarker&, const BadMarker&) = default;
};

struct CitingSentence {
    text::Span span{};
    std::vector<Marker> markers{};  // in order; none for a sentence that cites nothing

    friend bool operator==(const CitingSentence&, const CitingSentence&) = default;
};

enum class BlockKind : std::uint8_t {
    heading,
    paragraph,
    list_item,
    quote,
    code,
};

struct Block {
    BlockKind kind = BlockKind::paragraph;
    text::Span span{};                        // the block's lines
    std::vector<CitingSentence> sentences{};  // none in code

    friend bool operator==(const Block&, const Block&) = default;
};

struct CitedText {
    std::vector<Block> blocks{};
    std::vector<BadMarker> bad_markers{};

    // Every item cited, once, in the order first cited.
    [[nodiscard]] std::vector<Citation> cited() const;

    friend bool operator==(const CitedText&, const CitedText&) = default;
};

// The blocks, sentences and markers of `markdown` (see the header comment).
// `syntax` must satisfy its comment.
[[nodiscard]] CitedText parse_cited(std::string_view markdown, const CitationSyntax& syntax = {});

// The text of `span`, a span of the parsed text, without its markers and the
// spaces before them: what a reader sees, and what checks compare. "He hedges
// [S42]." gives "He hedges.". Bad markers are kept: they are text until
// repaired.
[[nodiscard]] std::string without_markers(std::string_view markdown, const CitedText& parsed,
                                          text::Span span);

// The inline code of `span`, a span of `markdown`: from a run of backticks to
// the next run of as many, as CommonMark reads it; a run never matched is
// text. Inside, nothing is a marker, and no quote mark opens a quotation.
[[nodiscard]] std::vector<text::Span> inline_code(std::string_view markdown, text::Span span);

}  // namespace rr::grounding
