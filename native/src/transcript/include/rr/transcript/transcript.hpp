// rr/transcript/transcript.hpp — what was said, sentence by sentence.
//
// Why this exists
//   A video's or a podcast's words arrive as captions or speech recognition:
//   words with times, cut anywhere. Alfred stores what was said as sentences,
//   numbered S1…Sn in the order said, each with when it was said and, when
//   known, who said it. Each sentence becomes a segment of the source, anchored
//   by its time span, so an answer that cites it can link to its moment of the
//   video ("&t=754"). rr/transcript/sentences.hpp cuts timed words into them.
//
// Thread-safety: plain values.
#pragma once

#include <optional>
#include <string>
#include <vector>

#include <rr/core/short_id.hpp>
#include <rr/core/time_span.hpp>

namespace rr::transcript {

using SentenceId = ShortId<'S'>;  // a sentence of the transcript: S1, S2, …

struct Sentence {
    SentenceId id;
    std::string text;                      // as kept: NFC (rr/text/unicode.hpp)
    TimeSpan span;                         // when it was said
    std::optional<std::string> speaker{};  // who said it, when known; never guessed

    friend bool operator==(const Sentence&, const Sentence&) = default;
};

struct Transcript {
    std::vector<Sentence> sentences{};  // S1, S2, … Sn, in the order said

    // The sentence `id`, or nullptr.
    [[nodiscard]] const Sentence* find(SentenceId id) const noexcept;

    friend bool operator==(const Transcript&, const Transcript&) = default;
};

}  // namespace rr::transcript
