#include <rr/transcript/transcript.hpp>

#include <algorithm>
#include <cstddef>

namespace rr::transcript {

const Sentence* Transcript::find(SentenceId id) const noexcept {
    // S1…Sn sit at their number's place in a transcript cut by transcript_of();
    // one built otherwise is searched.
    const std::size_t index = id.number() - 1;
    if (index < sentences.size() && sentences[index].id == id) {
        return &sentences[index];
    }
    const auto found = std::ranges::find(sentences, id, &Sentence::id);
    return found == sentences.end() ? nullptr : &*found;
}

}  // namespace rr::transcript
