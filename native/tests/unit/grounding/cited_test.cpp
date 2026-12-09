#include <rr/grounding/cited.hpp>

#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

#include <rr/text/span.hpp>

namespace rr::grounding {
namespace {

using Texts = std::vector<std::string>;

// Each sentence of every block, as its text and what its markers cite ("S12").
using Cited = std::vector<std::pair<std::string, Texts>>;

// Each bad marker, as what was written and why it is bad.
using Bad = std::vector<std::pair<std::string, std::string>>;

Cited cited_by_sentence(std::string_view markdown, const CitationSyntax& syntax = {}) {
    Cited found;
    for (const Block& block : parse_cited(markdown, syntax).blocks) {
        for (const CitingSentence& sentence : block.sentences) {
            Texts citations;
            citations.reserve(sentence.markers.size());
            for (const Marker& marker : sentence.markers) {
                citations.push_back(marker.citation.str());
            }
            found.emplace_back(std::string{text::text_of(markdown, sentence.span)}, std::move(citations));
        }
    }
    return found;
}

Bad bad_markers(std::string_view markdown, const CitationSyntax& syntax = {}) {
    Bad found;
    for (const BadMarker& bad : parse_cited(markdown, syntax).bad_markers) {
        found.emplace_back(std::string{text::text_of(markdown, bad.span)}, bad.reason);
    }
    return found;
}

std::vector<BlockKind> kinds(std::string_view markdown) {
    std::vector<BlockKind> found;
    for (const Block& block : parse_cited(markdown).blocks) {
        found.push_back(block.kind);
    }
    return found;
}

// What the text cites, each item once, in order.
Texts cited(std::string_view markdown) {
    Texts found;
    for (const Citation& citation : parse_cited(markdown).cited()) {
        found.push_back(citation.str());
    }
    return found;
}

TEST(Cited, SentencesCiteTheItemsOfTheirMarkers) {
    EXPECT_EQ(cited_by_sentence("He hedges: \"I could be wrong\" [S42]. The data came first [S41][P3]."),
              (Cited{{"He hedges: \"I could be wrong\" [S42].", {"S42"}},
                     {"The data came first [S41][P3].", {"S41", "P3"}}}));
}

TEST(Cited, MarkersKnowWhatTheyCiteAndWhereTheyAre) {
    constexpr std::string_view kText = "Water boils [E12].";
    const CitedText parsed = parse_cited(kText);
    ASSERT_EQ(parsed.blocks.size(), 1U);
    ASSERT_EQ(parsed.blocks[0].sentences.size(), 1U);
    const std::vector<Marker>& markers = parsed.blocks[0].sentences[0].markers;
    ASSERT_EQ(markers.size(), 1U);
    EXPECT_EQ(markers[0].citation.str(), "E12");
    EXPECT_EQ(text::text_of(kText, markers[0].span), "[E12]");
}

TEST(Cited, CitationsAreWrittenAsTheirLetterAndNumber) {
    EXPECT_EQ((Citation{.letter = 'P', .number = 7}).str(), "P7");
    EXPECT_EQ(Citation{}.str(), "S1");
    EXPECT_TRUE((Citation{.letter = 'P', .number = 9}) < (Citation{.letter = 'S', .number = 1}))
        << "ordered by letter first";
    EXPECT_TRUE((Citation{.letter = 'S', .number = 2}) < (Citation{.letter = 'S', .number = 10}))
        << "then by number, not as text";
}

TEST(Cited, ASentenceMayCiteNothing) {
    EXPECT_EQ(cited_by_sentence("Let us turn to the second part. It starts with water [S7]."),
              (Cited{{"Let us turn to the second part.", {}}, {"It starts with water [S7].", {"S7"}}}));
}

TEST(Cited, AMarkerAfterTheTerminatorBelongsToItsSentence) {
    EXPECT_EQ(cited_by_sentence("Water boils at sea level. [S12] Ice melts. [S13][E2]"),
              (Cited{{"Water boils at sea level. [S12]", {"S12"}}, {"Ice melts. [S13][E2]", {"S13", "E2"}}}));
}

TEST(Cited, AMarkerAtTheStartOfABlockStaysInIt) {
    EXPECT_EQ(cited_by_sentence("[S3] Water boils."), (Cited{{"[S3] Water boils.", {"S3"}}}));
    EXPECT_EQ(cited_by_sentence("[S3]. Water boils."), (Cited{{"[S3]. Water boils.", {"S3"}}}))
        << "a first sentence of markers alone joins the one after";
}

TEST(Cited, ABlockOfMarkersAloneIsOneSentence) {
    EXPECT_EQ(cited_by_sentence("[S3][P4]"), (Cited{{"[S3][P4]", {"S3", "P4"}}}));
}

TEST(Cited, CitationsOfSeveralIdsAreBad) {
    EXPECT_EQ(bad_markers("one [S41, S43] two [S41, P3] three [S41 and P3] four [S41 type 3]"),
              (Bad{{"[S41, S43]", "one id per marker: [S41][S43]"},
                   {"[S41, P3]", "one id per marker: [S41][P3]"},
                   {"[S41 and P3]", "one id per marker: [S41][P3]"},
                   {"[S41 type 3]", "one id per marker: [S41][S3]"}}))
        << R"(a letter names the ids after it only where it starts a word: the "e" of "type" names none)";
    EXPECT_EQ(bad_markers("one [S41-S43] two [S41 to 43] three [S41\u2013S43]"),
              (Bad{{"[S41-S43]", "one id per marker, each id of a range too: [S41]\u2026[S43]"},
                   {"[S41 to 43]", "one id per marker, each id of a range too: [S41]\u2026[S43]"},
                   {"[S41\u2013S43]", "one id per marker, each id of a range too: [S41]\u2026[S43]"}}));
}

TEST(Cited, CitationsWrittenOtherwiseAreBad) {
    EXPECT_EQ(bad_markers("one [s41] two [ S41 ] three [S041] four [S 41] five [p3]"),
              (Bad{{"[s41]", "write it [S41]"},
                   {"[ S41 ]", "write it [S41]"},
                   {"[S041]", "write it [S41]"},
                   {"[S 41]", "write it [S41]"},
                   {"[p3]", "write it [P3]"}}));
    EXPECT_EQ(bad_markers("one [S0] two [P0] three [S] four [E#] five [S41 above]"),
              (Bad{{"[S0]", "ids are numbered from 1: [S1] is the first"},
                   {"[P0]", "ids are numbered from 1: [P1] is the first"},
                   {"[S]", "the number is missing: cite it as [S12]"},
                   {"[E#]", "the number is missing: cite it as [E12]"},
                   {"[S41 above]", "a marker holds one id only: [S41]"}}));
}

TEST(Cited, IdsRunFromOneToTheLargestShortId) {
    EXPECT_EQ(cited("Far [S999999999]."), Texts{"S999999999"});
    EXPECT_EQ(bad_markers("Too far [S1234567890]."), (Bad{{"[S1234567890]", "no item has that number"}}));
    EXPECT_EQ(bad_markers("Padded [S0000000001]."), (Bad{{"[S0000000001]", "write it [S1]"}}))
        << "leading zeros do not make a number too large: they are written away";
}

TEST(Cited, AnUnclosedMarkerIsBad) {
    EXPECT_EQ(bad_markers("Water boils [S12. Ice melts [S13]."),
              (Bad{{"[S12. Ice melts ", "an unclosed marker: close it with ]"}}));
    EXPECT_EQ(bad_markers("At the end [S12"), (Bad{{"[S12", "an unclosed marker: close it with ]"}}));
    // A bracket is read 64 bytes far at most: here the limit falls inside the
    // two bytes of the "é", and the marker ends before it, not halfway through.
    const std::string cut_short = "[S1 " + std::string(60, 'a') + "\u00E9 and more";
    EXPECT_EQ(bad_markers(cut_short),
              (Bad{{"[S1 " + std::string(60, 'a'), "an unclosed marker: close it with ]"}}));
}

TEST(Cited, BracketsThatAreNoCitationsAreText) {
    EXPECT_TRUE(bad_markers("[Applause] [1] [see above] [a] [Sic] [Pause] [Example] [Video] [] [V3] [s] [s#]")
                    .empty());
    EXPECT_EQ(cited_by_sentence("[Applause] They laughed."), (Cited{{"[Applause] They laughed.", {}}}));
}

TEST(Cited, OnlyTheSyntaxsLettersAreCited) {
    EXPECT_TRUE(parse_cited("Apollo [A3] landed [V2].").cited().empty()) << "S, P and E are cited by default";
    const CitationSyntax atoms{.letters = "A"};
    EXPECT_EQ(cited_by_sentence("Boils [A12]. Melts [S3].", atoms),
              (Cited{{"Boils [A12].", {"A12"}}, {"Melts [S3].", {}}}));
    EXPECT_EQ(bad_markers("one [a3] two [S3]", atoms), (Bad{{"[a3]", "write it [A3]"}}));
    EXPECT_EQ(bad_markers("one [A1, S2]", CitationSyntax{.letters = "AS"}),
              (Bad{{"[A1, S2]", "one id per marker: [A1][S2]"}}));
}

TEST(Cited, ASyntaxCitesUppercaseLettersEachOnce) {
    EXPECT_TRUE(well_formed(CitationSyntax{}));
    EXPECT_TRUE(well_formed(CitationSyntax{.letters = "Z"}));
    for (const std::string_view letters : {"", "s", "SS", "S1", "SPS"}) {
        EXPECT_FALSE(well_formed(CitationSyntax{.letters = std::string{letters}}))
            << "letters \"" << letters << '"';
    }
}

TEST(CitedDeathTest, ParsingAssertsTheSyntaxIsWellFormed) {
    for (const std::string_view letters : {"", "s", "SS", "S1", "SPS"}) {
        EXPECT_DEATH((void)parse_cited("x", CitationSyntax{.letters = std::string{letters}}),
                     "uppercase ASCII letters")
            << "letters \"" << letters << '"';
    }
}

TEST(Cited, CodeHoldsNoMarkers) {
    EXPECT_EQ(cited_by_sentence("Use `x[S1]` here [S2]."), (Cited{{"Use `x[S1]` here [S2].", {"S2"}}}));
    EXPECT_TRUE(bad_markers("Use ``a[S0]b`` freely.").empty());
    EXPECT_TRUE(bad_markers("Use ``a`[S0]`b`` freely.").empty())
        << "code closes on a run as long as it opened";
    EXPECT_TRUE(bad_markers("```\nv[S0] = 2;\n```").empty());
    constexpr std::string_view kFenced = "Code:\n\n```\nv[S1] = 2;\n```\n\nAfter [S3].";
    const CitedText parsed = parse_cited(kFenced);
    ASSERT_EQ(parsed.blocks.size(), 3U);
    EXPECT_EQ(parsed.blocks[1].kind, BlockKind::code);
    EXPECT_TRUE(parsed.blocks[1].sentences.empty());
    EXPECT_EQ(cited(kFenced), Texts{"S3"});
}

TEST(Cited, AnEscapedBracketIsText) {
    EXPECT_EQ(cited_by_sentence("Written as \\[S1] here [S2]."),
              (Cited{{"Written as \\[S1] here [S2].", {"S2"}}}));
    EXPECT_TRUE(bad_markers("Written as \\[S0].").empty());
}

TEST(Cited, UnmatchedBackticksAreText) {
    EXPECT_EQ(cited_by_sentence("A lone ` here [S2]."), (Cited{{"A lone ` here [S2].", {"S2"}}}));
}

TEST(Cited, InlineCodeRunsToAnEqualRunOfBackticks) {
    const std::string_view markdown = "Use `a`, ``b ` c`` and a lone ` here.";
    std::vector<std::string_view> code;
    for (const text::Span& span : inline_code(markdown, text::Span{.begin = 0, .end = markdown.size()})) {
        code.push_back(text::text_of(markdown, span));
    }
    EXPECT_EQ(code, (std::vector<std::string_view>{"`a`", "``b ` c``"}));
    EXPECT_TRUE(inline_code(markdown, text::Span{.begin = 4, .end = 6}).empty())
        << "within \"`a\" alone, the run is never matched";
}

TEST(Cited, BlocksAreMarkdowns) {
    constexpr std::string_view kText =
        "# Title [S1]\n\nA paragraph\nthat wraps [S2].\n\n- an item [S3]\n- another\n"
        "1. numbered\n\n> quoted\n> on [S4]\n\n```cpp\ncode\n```\n";
    EXPECT_EQ(kinds(kText),
              (std::vector<BlockKind>{BlockKind::heading, BlockKind::paragraph, BlockKind::list_item,
                                      BlockKind::list_item, BlockKind::list_item, BlockKind::quote,
                                      BlockKind::code}));
    EXPECT_EQ(cited_by_sentence(kText), (Cited{{"Title [S1]", {"S1"}},
                                               {"A paragraph\nthat wraps [S2].", {"S2"}},
                                               {"an item [S3]", {"S3"}},
                                               {"another", {}},
                                               {"numbered", {}},
                                               {"quoted\n> on [S4]", {"S4"}}}));
}

TEST(Cited, AHeadingIsOneToSixHashesAndASpace) {
    EXPECT_EQ(kinds("#5 is a hashtag\n\n####### is too many\n\n###### Six"),
              (std::vector<BlockKind>{BlockKind::paragraph, BlockKind::paragraph, BlockKind::heading}));
}

TEST(Cited, AFenceClosesOnlyWithOneAsLong) {
    EXPECT_EQ(cited("````\n```\nstill code [S1]\n````\n\nAfter [S2]."), Texts{"S2"});
}

TEST(Cited, AFenceNeverClosedRunsToTheEnd) {
    EXPECT_EQ(kinds("Text.\n\n```\nnever closed [S1].\n\nstill code"),
              (std::vector<BlockKind>{BlockKind::paragraph, BlockKind::code}));
    EXPECT_TRUE(cited("```\n[S1]").empty());
}

TEST(Cited, CarriageReturnsEndLines) {
    EXPECT_EQ(kinds("# Title\r\n\r\nText [S1].\r\n"),
              (std::vector<BlockKind>{BlockKind::heading, BlockKind::paragraph}));
    EXPECT_EQ(kinds("One [S1].\r\n\r\nTwo [S2].\r\n"),
              (std::vector<BlockKind>{BlockKind::paragraph, BlockKind::paragraph}))
        << "a blank line ended by CRLF is blank";
}

TEST(Cited, CitedListsEachItemOnceInOrder) {
    EXPECT_EQ(cited("B [S2]. A [S1][S2]. C [P2]. D [S1]."), (Texts{"S2", "S1", "P2"}))
        << "S2 and P2 are two items: an item is its letter and its number";
}

TEST(Cited, WithoutMarkersIsWhatAReaderSees) {
    constexpr std::string_view kText = "He hedges [S42]. Data first [S41][P3]. Keep [s7].";
    const CitedText parsed = parse_cited(kText);
    EXPECT_EQ(without_markers(kText, parsed, text::Span{.begin = 0, .end = kText.size()}),
              "He hedges. Data first. Keep [s7].")
        << "bad markers stay: they are text until repaired";
    ASSERT_EQ(parsed.blocks.size(), 1U);
    ASSERT_EQ(parsed.blocks[0].sentences.size(), 3U);
    EXPECT_EQ(without_markers(kText, parsed, parsed.blocks[0].sentences[1].span), "Data first.");
    EXPECT_EQ(without_markers("[S1] Starts.", parse_cited("[S1] Starts."), text::Span{.begin = 0, .end = 12}),
              "Starts.");
}

TEST(Cited, AnEmptyTextHasNoBlocks) {
    EXPECT_TRUE(parse_cited("").blocks.empty());
    EXPECT_TRUE(parse_cited("\n\n  \n").blocks.empty());
}

}  // namespace
}  // namespace rr::grounding
