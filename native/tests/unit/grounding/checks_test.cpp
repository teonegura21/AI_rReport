#include <rr/grounding/checks.hpp>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <limits>
#include <ostream>
#include <string>
#include <string_view>
#include <vector>

#include <gtest/gtest.h>

#include <rr/text/numbers.hpp>
#include <rr/text/span.hpp>
#include <rr/text/unicode.hpp>

namespace rr::grounding {
namespace {

using Texts = std::vector<std::string>;
using Evidence = std::vector<std::string_view>;

// A selector as a test states it, in reading order, and printed so.
struct Selector {
    std::string prefix{};
    std::string exact{};
    std::string suffix{};

    friend bool operator==(const Selector&, const Selector&) = default;
    friend void PrintTo(const Selector& selector, std::ostream* out) {
        *out << '"' << selector.prefix << "\" [\"" << selector.exact << "\"] \"" << selector.suffix << '"';
    }
};

Selector seen(const TextQuote& quote) {
    return Selector{.prefix = quote.prefix, .exact = quote.exact, .suffix = quote.suffix};
}

// A match as a test states it: the source's own words where the quote aligned.
struct Match {
    bool verbatim = false;
    double identity = 0.0;
    std::string source{};
    Selector selector{};

    friend bool operator==(const Match&, const Match&) = default;
    friend void PrintTo(const Match& match, std::ostream* out) {
        *out << (match.verbatim ? "verbatim" : "not verbatim") << ", identity " << match.identity << ", at \""
             << match.source << "\", ";
        PrintTo(match.selector, out);
    }
};

Match seen(const QuoteMatch& match, std::string_view source) {
    return Match{.verbatim = match.verbatim,
                 .identity = match.identity,
                 .source = std::string{text::text_of(source, match.source)},
                 .selector = seen(match.selector)};
}

// The text of each quotation of the whole of `markdown`.
Texts quoted(std::string_view markdown) {
    Texts found;
    for (const text::Span& span : quotations(markdown, text::Span{.begin = 0, .end = markdown.size()})) {
        found.emplace_back(text::text_of(markdown, span));
    }
    return found;
}

// The span of the first `words` in `whole`.
text::Span span_of(std::string_view whole, std::string_view words) {
    const std::size_t begin = whole.find(words);
    EXPECT_NE(begin, std::string_view::npos) << '"' << words << "\" is not in \"" << whole << '"';
    return text::Span{.begin = begin, .end = begin + words.size()};
}

// ---- quotations ------------------------------------------------------------

TEST(Quotations, StandBetweenDoubleQuotesCurlyOrStraight) {
    EXPECT_EQ(quoted("She said \u201Cgrowth is not the goal\u201D and \"we will see\" today."),
              (Texts{"growth is not the goal", "we will see"}));
}

// Each inch mark is followed by a quotation: one taken for an opening would
// swallow the text up to it, and the quotation would come out wrong.
TEST(Quotations, AStraightQuoteAfterALetterOrADigitIsAnInchMark) {
    EXPECT_EQ(quoted("A 13\" screen, and \"a quote here\"."), Texts{"a quote here"}) << "after a digit";
    EXPECT_EQ(quoted("The x\" mark, and \"a quote here\"."), Texts{"a quote here"}) << "after a letter";
    EXPECT_EQ(quoted("The e\u0301\" mark, and \"a quote here\"."), Texts{"a quote here"})
        << "after a combining mark, which belongs to its letter's word";
}

TEST(Quotations, QuoteMarksInCodeAreCode) {
    EXPECT_EQ(quoted("Run `print(\"hi there\")` and \u201Csay it out loud\u201D."), Texts{"say it out loud"});
    EXPECT_EQ(quoted("\u201Copen `\u201D` still\u201D"), Texts{"open `\u201D` still"})
        << "a closing mark in code closes nothing";
}

TEST(Quotations, AQuoteMarkNeverClosedOpensNothing) {
    EXPECT_TRUE(quoted("He said \u201Cnever closed").empty());
    EXPECT_TRUE(quoted("\"never closed").empty());
    EXPECT_EQ(quoted("odd\u201D then \u201Creal one here\u201D"), Texts{"real one here"})
        << "a closing mark with nothing open is text";
}

TEST(Quotations, QuoteMarksOfTheOtherKindAreText) {
    EXPECT_EQ(quoted("\"a \u201Cb\u201D c\""), Texts{"a \u201Cb\u201D c"});
    EXPECT_EQ(quoted("\u201Ca \"b\" c\u201D"), Texts{"a \"b\" c"});
}

TEST(Quotations, AreFoundWithinASpanInTheTextsOffsets) {
    constexpr std::string_view kText = "First \u201Cnot this one\u201D. Then \u201Cthis quoted text\u201D.";
    const text::Span within{.begin = kText.find("Then"), .end = kText.size()};
    const std::vector<text::Span> found = quotations(kText, within);
    ASSERT_EQ(found.size(), 1U);
    EXPECT_EQ(text::text_of(kText, found[0]), "this quoted text");
}

TEST(Quotations, OneMayOpenWhereTheSpanBegins) {
    constexpr std::string_view kText = "ab\"cd ef gh\"";
    const std::vector<text::Span> found = quotations(kText, text::Span{.begin = 2, .end = kText.size()});
    ASSERT_EQ(found.size(), 1U) << "the 'b' before the span does not make its quote mark an inch mark";
    EXPECT_EQ(text::text_of(kText, found[0]), "cd ef gh");
}

// ---- held quotations and their parts ---------------------------------------

TEST(HeldQuotation, HasThreeTermsOrMore) {
    EXPECT_EQ(kHeldQuotationWords, 3U);
    EXPECT_TRUE(held_quotation("growth is not"));
    EXPECT_TRUE(held_quotation("up 37 percent")) << "a number is a term";
    EXPECT_FALSE(held_quotation("growth is")) << "a name, a title or a term";
    EXPECT_FALSE(held_quotation("\u2026 \u2014 !"));
    EXPECT_FALSE(held_quotation(""));
}

TEST(QuotationParts, AreCutAtEachEllipsis) {
    EXPECT_EQ(quotation_parts("we grow \u2026 then we stop"), (Texts{"we grow ", " then we stop"}));
    EXPECT_EQ(quotation_parts("a ... b [...] c [\u2026] d"), (Texts{"a ", " b ", " c ", " d"}));
    EXPECT_EQ(quotation_parts("a....b"), (Texts{"a", ".b"}))
        << "three dots make an ellipsis; the fourth is text";
}

TEST(QuotationParts, ABracketedEllipsisIsCutWhole) {
    EXPECT_EQ(quotation_parts("a [\u2026] b"), (Texts{"a ", " b"}));
    EXPECT_EQ(quotation_parts("a [...] b"), (Texts{"a ", " b"}));
}

TEST(QuotationParts, KeepEveryPartEmptyOnesToo) {
    EXPECT_EQ(quotation_parts(""), Texts{""});
    EXPECT_EQ(quotation_parts("no ellipsis here"), Texts{"no ellipsis here"});
    EXPECT_EQ(quotation_parts("\u2026starts"), (Texts{"", "starts"}));
    EXPECT_EQ(quotation_parts("ends..."), (Texts{"ends", ""}));
    EXPECT_EQ(quotation_parts("a\u2026\u2026b"), (Texts{"a", "", "b"}));
}

// ---- selectors --------------------------------------------------------------

constexpr std::string_view kFox = "The quick brown fox jumps over the lazy dog";

TEST(QuoteSelector, GivesTheWordsAndTheirContext) {
    EXPECT_EQ(seen(quote_selector(kFox, span_of(kFox, "fox"), 4)),
              (Selector{.prefix = "own ", .exact = "fox", .suffix = " jum"}));
}

TEST(QuoteSelector, StopsAtTheTextsEnds) {
    EXPECT_EQ(seen(quote_selector(kFox, span_of(kFox, "The"), 10)),
              (Selector{.prefix = "", .exact = "The", .suffix = " quick bro"}));
    EXPECT_EQ(seen(quote_selector(kFox, span_of(kFox, "dog"), 5)),
              (Selector{.prefix = "lazy ", .exact = "dog", .suffix = ""}));
}

TEST(QuoteSelector, CountsCodePointsNotBytes) {
    constexpr std::string_view kText = "caf\u00E9 \u2615 na\u00EFve \U0001F642 end";
    EXPECT_EQ(seen(quote_selector(kText, span_of(kText, "na\u00EFve"), 2)),
              (Selector{.prefix = "\u2615 ", .exact = "na\u00EFve", .suffix = " \U0001F642"}));
}

TEST(QuoteSelector, ContextFromNothingToEverything) {
    EXPECT_EQ(seen(quote_selector(kFox, span_of(kFox, "fox"), 0)), (Selector{.exact = "fox"}));
    const Selector everything{
        .prefix = "The quick brown ", .exact = "fox", .suffix = " jumps over the lazy dog"};
    EXPECT_EQ(seen(quote_selector(kFox, span_of(kFox, "fox"), std::numeric_limits<std::size_t>::max())),
              everything)
        << "a context too large to count in bytes is all of the text";
    EXPECT_EQ(
        seen(quote_selector(kFox, span_of(kFox, "fox"), (std::numeric_limits<std::size_t>::max() / 4) + 1)),
        everything)
        << "its bytes saturate: four times 2^62 would wrap to no bytes at all";
    EXPECT_EQ(seen(quote_selector(kFox, text::Span{.begin = 4, .end = 4}, 3)),
              (Selector{.prefix = "he ", .exact = "", .suffix = "qui"}))
        << "an empty span has context too";
}

// Texts with code points of every width: ASCII; two-byte accents; three-byte
// symbols and Chinese; four-byte emoji; combining marks; and bytes that are no
// UTF-8 at all (a stray continuation byte, a cut sequence, a lone lead byte, an
// overlong form), which code_points() reads as one-byte U+FFFDs.
Texts mixed_texts() {
    return {
        "plain words in a row",
        "caf\u00E9 na\u00EFve \u00FCber se\u00F1or",
        "\u2615 tea \u20AC5 \u4E2D\u6587 text",
        "\U0001F642 smile \U0001F680\U0001F680 go",
        "e\u0301 and a\u0308 marks",
        std::string{"ab\x80"} + "cd" + "\xE2\x82" + "xy" + "\xF0" + "z " + "\xC0\x80" + "end",
    };
}

// Where each code point of `whole` begins, then its end.
std::vector<std::size_t> boundaries(std::string_view whole) {
    std::vector<std::size_t> cuts;
    for (const text::CodePoint& point : text::code_points(whole)) {
        cuts.push_back(point.begin);
    }
    cuts.push_back(whole.size());
    return cuts;
}

// The selector of the span from cut `first` to cut `last` of `whole`, as all
// of its code points give it: the reference quote_selector(), which reads only
// near the span, must equal.
Selector whole_text_selector(std::string_view whole, const std::vector<std::size_t>& cuts, std::size_t first,
                             std::size_t last, std::size_t context) {
    const std::size_t prefix = cuts[first - std::min(first, context)];
    const std::size_t suffix = cuts[last + std::min(context, cuts.size() - 1 - last)];
    return Selector{.prefix = std::string{whole.substr(prefix, cuts[first] - prefix)},
                    .exact = std::string{whole.substr(cuts[first], cuts[last] - cuts[first])},
                    .suffix = std::string{whole.substr(cuts[last], suffix - cuts[last])}};
}

TEST(QuoteSelector, IsWhatReadingTheWholeTextGives) {
    constexpr std::array<std::size_t, 6> kContexts{0, 1, 2, 3, 5, 8};
    for (const std::string& sample : mixed_texts()) {
        const std::vector<std::size_t> cuts = boundaries(sample);
        for (std::size_t first = 0; first < cuts.size(); ++first) {
            for (std::size_t last = first; last < cuts.size(); ++last) {
                const text::Span span{.begin = cuts[first], .end = cuts[last]};
                for (const std::size_t context : kContexts) {
                    ASSERT_EQ(seen(quote_selector(sample, span, context)),
                              whole_text_selector(sample, cuts, first, last, context))
                        << "in \"" << sample << "\", the span [" << span.begin << ", " << span.end
                        << ") with a context of " << context;
                }
            }
        }
    }
}

TEST(QuoteSelectorDeathTest, TakesASpanOfTheText) {
    EXPECT_DEATH((void)quote_selector("abc", text::Span{.begin = 2, .end = 5}), "the span is of the text");
    EXPECT_DEATH((void)quote_selector("abc", text::Span{.begin = 2, .end = 1}), "the span is of the text");
}

// ---- matching quotes --------------------------------------------------------

constexpr std::string_view kSaid = "She said that growth is not the goal, and left.";

TEST(MatchQuote, FindsAVerbatimQuoteAndAnchorsIt) {
    EXPECT_EQ(
        seen(match_quote("growth is not the goal", kSaid), kSaid),
        (Match{.verbatim = true,
               .identity = 1.0,
               .source = "growth is not the goal",
               .selector = {
                   .prefix = "She said that ", .exact = "growth is not the goal", .suffix = ", and left."}}));
}

TEST(MatchQuote, ComparesWordsNotCasePunctuationOrAccents) {
    EXPECT_TRUE(match_quote("Growth, is NOT the goal!", kSaid).verbatim);
    EXPECT_TRUE(match_quote("caf\u00E9 society rules", "the cafe society rules here").verbatim);
    EXPECT_TRUE(match_quote("don\u2019t stop now", "so don't stop now").verbatim);
}

TEST(MatchQuote, ASoftenedQuoteIsCloseNotVerbatim) {
    const QuoteMatch match = match_quote("growth is never the goal", kSaid);
    EXPECT_EQ(seen(match, kSaid), (Match{.verbatim = false,
                                         .identity = 0.8,
                                         .source = "growth is not the goal",
                                         .selector = {.prefix = "She said that ",
                                                      .exact = "growth is not the goal",
                                                      .suffix = ", and left."}}))
        << "four of its five terms, in order, with one edit";
    EXPECT_TRUE(match.close()) << "the source's words are offered as the fix";
}

TEST(MatchQuote, IsCloseFromHalfItsTermsMatched) {
    const QuoteMatch half = match_quote("growth is good news", kSaid);
    EXPECT_DOUBLE_EQ(half.identity, 0.5);
    EXPECT_EQ(text::text_of(kSaid, half.source), "growth is");
    EXPECT_TRUE(half.close());
    const QuoteMatch less = match_quote("growth is a big word", kSaid);
    EXPECT_DOUBLE_EQ(less.identity, 0.4);
    EXPECT_FALSE(less.close());
}

TEST(MatchQuote, ADistantQuoteAlignsSomewhereButIsNotClose) {
    const QuoteMatch match = match_quote("the moon is made of cheese", kSaid);
    EXPECT_FALSE(match.verbatim);
    EXPECT_DOUBLE_EQ(match.identity, 1.0 / 6.0) << "one term of six";
    EXPECT_FALSE(match.source.empty());
    EXPECT_FALSE(match.close());
}

TEST(MatchQuote, NothingAlignedIsNoMatch) {
    EXPECT_EQ(seen(match_quote("zebra quantum", kSaid), kSaid), Match{});
    EXPECT_EQ(seen(match_quote("\u2026 !", kSaid), kSaid), Match{})
        << "a quote without terms matches nothing";
    EXPECT_EQ(seen(match_quote("growth", ""), ""), Match{});
}

TEST(MatchQuote, AnchorsWithTheContextAsked) {
    EXPECT_EQ(seen(match_quote("growth is not the goal", kSaid, 5).selector),
              (Selector{.prefix = "that ", .exact = "growth is not the goal", .suffix = ", and"}));
}

TEST(QuoteMatchClose, NeedsHalfTheTermsAndSomethingAligned) {
    EXPECT_TRUE((QuoteMatch{.identity = kCloseIdentity, .source = {.begin = 0, .end = 1}}).close());
    EXPECT_FALSE(
        (QuoteMatch{.identity = std::nextafter(kCloseIdentity, 0.0), .source = {.begin = 0, .end = 1}})
            .close());
    EXPECT_FALSE((QuoteMatch{.identity = 1.0}).close()) << "with nothing aligned, there is nothing to offer";
}

// ---- numbers and names ------------------------------------------------------

// The text of each number of `sentence` that no text of `evidence` states.
Texts unsupported_numbers_of(std::string_view sentence, const Evidence& evidence) {
    Texts found;
    for (const text::NumberMention& number : unsupported_numbers(sentence, evidence)) {
        found.emplace_back(text::text_of(sentence, number.span));
    }
    return found;
}

// The text of each name of `sentence` that no text of `evidence` mentions.
Texts unsupported_names_of(std::string_view sentence, const Evidence& evidence) {
    Texts found;
    for (const text::Span& span : unsupported_names(sentence, evidence)) {
        found.emplace_back(text::text_of(sentence, span));
    }
    return found;
}

TEST(UnsupportedNumbers, AreThoseNoEvidenceStatesByValue) {
    const Evidence evidence{"It grew thirty-seven percent in 2021."};
    EXPECT_TRUE(unsupported_numbers_of("Growth was 37% in 2021.", evidence).empty());
    EXPECT_EQ(unsupported_numbers_of("Growth was 38% in 2021.", evidence), Texts{"38%"});
    EXPECT_TRUE(unsupported_numbers_of("It reached 1.5 million users.", {"1,500,000 users"}).empty());
}

TEST(UnsupportedNumbers, KeepTheirUnit) {
    EXPECT_EQ(unsupported_numbers_of("It rose 37 points.", {"It rose 37%."}), Texts{"37"});
    EXPECT_EQ(unsupported_numbers_of("The 3rd attempt worked.", {"Three attempts were made."}), Texts{"3rd"});
}

TEST(UnsupportedNumbers, AnyEvidenceMayStateEachInOrder) {
    EXPECT_TRUE(unsupported_numbers_of("It grew 37% by 2021.", {"37% growth", "as of 2021"}).empty());
    EXPECT_EQ(unsupported_numbers_of("We ate 5 apples, 7 pears and 9 plums.", {"7 pears"}),
              (Texts{"5", "9"}));
    EXPECT_EQ(unsupported_numbers_of("We ate 5 apples.", {}), Texts{"5"})
        << "without evidence, nothing is stated";
}

TEST(UnsupportedNumbers, ASentencesBareOneIsNotHeld) {
    EXPECT_TRUE(unsupported_numbers_of("No one knows, and one study says so.", {}).empty())
        << "a pronoun as often as a count";
    EXPECT_EQ(unsupported_numbers_of("It came first.", {}), Texts{"first"}) << "an ordinal is held";
    EXPECT_EQ(unsupported_numbers_of("It fell one percent.", {}), Texts{"one percent"})
        << "a percentage is held";
}

TEST(UnsupportedNumbers, TheEvidencesOneSupportsA1) {
    EXPECT_TRUE(unsupported_numbers_of("Only 1 study found it.", {"Only one study found it."}).empty())
        << R"(answers paraphrase: "one study" is "1 study")";
    EXPECT_EQ(unsupported_numbers_of("Only 1 study found it.", {}), Texts{"1"});
}

TEST(UnsupportedNames, AreThoseNoEvidenceMentions) {
    EXPECT_EQ(unsupported_names_of("They say Einstein and Bohr met Planck.", {"Bohr was there."}),
              (Texts{"Einstein", "Planck"}));
    EXPECT_TRUE(
        unsupported_names_of("We asked NASA about Marie Curie.", {"NASA said so.", "Curie wrote."}).empty())
        << "any evidence may mention each";
}

TEST(UnsupportedNames, ANameIsMentionedWholeOrByItsLastWord) {
    constexpr std::string_view kSentence = "We know Marie Curie won twice.";
    EXPECT_TRUE(unsupported_names_of(kSentence, {"marie curie won."}).empty()) << "folded";
    EXPECT_TRUE(unsupported_names_of(kSentence, {"Curie won the prize twice."}).empty());
    EXPECT_EQ(unsupported_names_of(kSentence, {"Marie won."}), Texts{"Marie Curie"});
}

TEST(UnsupportedNames, ANameOfOneWordIsMentionedWhole) {
    EXPECT_EQ(unsupported_names_of("We met Curie today.", {"Marie was there."}), Texts{"Curie"});
    EXPECT_TRUE(unsupported_names_of("We met Curie today.", {"in Curie's notes"}).empty());
}

}  // namespace
}  // namespace rr::grounding
