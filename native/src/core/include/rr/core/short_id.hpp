// rr/core/short_id.hpp — short, letter-prefixed ids: S12, P7, E3.
//
// Why this exists
//   Models read and write ids. A model shown an evidence packet names what it
//   cites by a short id it was shown ("[S3][P7]"), and code checks every id it
//   writes back. Two properties make that work:
//     * the written form is strict: the letter, then a number from 1 with no
//       leading zeros ("S12"; never "s12", "S 12", "S012" or "S0"). A model's
//       loose spelling is a problem to report and repair, never a guess;
//     * the letter is part of the type: ShortId<'S'> and ShortId<'P'> are
//       different types, so a segment id cannot be passed where a proposition
//       id is meant.
//   rReport numbered a transcript's sentences S1…Sn and its atoms A1…An this
//   way (its ADR-0006 and ADR-0009). Alfred keeps the type and gives each
//   module its own letters: the transcript's sentences (rr/transcript), and the
//   citation markers of a cited answer (rr/grounding).
//
// Thread-safety: plain values.
#pragma once

#include <compare>
#include <cstddef>
#include <cstdint>
#include <format>
#include <functional>
#include <optional>
#include <string>
#include <string_view>

#include <rr/core/assert.hpp>

namespace rr {

// The largest number a short id may have: nine digits, so the written form
// stays short and the number fits 32 bits.
inline constexpr std::uint32_t kShortIdMax = 999'999'999;

// The number of the short id written exactly as `text` with `letter` ("S12"
// with 'S' gives 12), or none: the letter, then a number from 1 to kShortIdMax
// with no leading zero. The one place the written form is decided, for
// ShortId<Letter> and for code that learns the letter at run time.
[[nodiscard]] constexpr std::optional<std::uint32_t> short_id_number(char letter,
                                                                     std::string_view text) noexcept {
    constexpr std::size_t kMaxDigits = 9;
    if (text.size() < 2 || text.size() > 1 + kMaxDigits || text.front() != letter || text[1] == '0') {
        return std::nullopt;
    }
    std::uint32_t number = 0;
    for (const char digit : text.substr(1)) {
        if (digit < '0' || digit > '9') {
            return std::nullopt;
        }
        number = (number * 10) + static_cast<std::uint32_t>(digit - '0');
    }
    return number;
}

template <char Letter>
class ShortId {
public:
    static_assert(Letter >= 'A' && Letter <= 'Z', "a short id's letter is an uppercase ASCII letter");

    static constexpr char kLetter = Letter;
    static constexpr std::uint32_t kMax = kShortIdMax;

    // `number` must be 1 to kMax: ids are numbered from 1.
    constexpr explicit ShortId(std::uint32_t number) : number_(number) {
        const bool numbered = number >= 1 && number <= kMax;
        RR_ASSERT(numbered, "short ids are numbered from 1 to 999,999,999");
    }

    // The id written exactly as `text` ("S12"), or none (short_id_number()).
    [[nodiscard]] static constexpr std::optional<ShortId> parse(std::string_view text) noexcept {
        const std::optional<std::uint32_t> number = short_id_number(Letter, text);
        return number.has_value() ? std::optional<ShortId>{ShortId{*number}} : std::nullopt;
    }

    [[nodiscard]] constexpr std::uint32_t number() const noexcept { return number_; }

    // "S12".
    [[nodiscard]] std::string str() const { return std::format("{}{}", Letter, number_); }

    friend constexpr auto operator<=>(const ShortId&, const ShortId&) = default;

private:
    std::uint32_t number_;
};

}  // namespace rr

template <char Letter>
struct std::hash<rr::ShortId<Letter>> {
    std::size_t operator()(const rr::ShortId<Letter>& id) const noexcept {
        return std::hash<std::uint32_t>{}(id.number());
    }
};

template <char Letter>
struct std::formatter<rr::ShortId<Letter>> : std::formatter<std::string_view> {
    auto format(const rr::ShortId<Letter>& id, std::format_context& context) const {
        return std::formatter<std::string_view>::format(id.str(), context);
    }
};
