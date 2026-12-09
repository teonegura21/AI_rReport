#include <rr/core/short_id.hpp>

#include <format>
#include <optional>
#include <string_view>
#include <unordered_set>

#include <gtest/gtest.h>

namespace rr {
namespace {

// The letters Alfred's citation markers use; any uppercase letter would do.
using SegmentId = ShortId<'S'>;
using PropositionId = ShortId<'P'>;
using EntityId = ShortId<'E'>;

TEST(ShortIds, AreWrittenAsTheirLetterAndNumber) {
    EXPECT_EQ(SegmentId{12}.str(), "S12");
    EXPECT_EQ(PropositionId{41}.str(), "P41");
    EXPECT_EQ(EntityId{3}.str(), "E3");
    EXPECT_EQ(std::format("cites {}", PropositionId{7}), "cites P7");
}

TEST(ShortIds, ParseOnlyTheirExactForm) {
    EXPECT_EQ(PropositionId::parse("P41"), PropositionId{41});
    EXPECT_EQ(PropositionId::parse("P999999999"), PropositionId{999'999'999});
    for (const std::string_view loose :
         {"", "P", "P0", "P041", "p41", "P 41", " P41", "P41 ", "P4x", "S41", "P-1", "P1234567890", "41"}) {
        EXPECT_EQ(PropositionId::parse(loose), std::nullopt) << loose;
    }
    EXPECT_EQ(SegmentId::parse("S12"), SegmentId{12});
    EXPECT_EQ(SegmentId::parse("P12"), std::nullopt) << "each kind of id has its own letter";
}

TEST(ShortIds, AreOrderedByNumber) {
    EXPECT_LT(SegmentId{2}, SegmentId{10});
    EXPECT_EQ(SegmentId{5}, SegmentId{5});
}

TEST(ShortIds, CanBeHashed) {
    const std::unordered_set<PropositionId> propositions{PropositionId{1}, PropositionId{2},
                                                         PropositionId{1}};
    EXPECT_EQ(propositions.size(), 2U);
}

TEST(ShortIdsDeathTest, AreNumberedFromOne) {
    EXPECT_DEATH((void)PropositionId{0}, "numbered from 1");
    EXPECT_DEATH((void)PropositionId{1'000'000'000}, "numbered from 1");
}

}  // namespace
}  // namespace rr
