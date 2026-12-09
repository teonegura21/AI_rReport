# rr_transcript — what was said, from captions or speech recognition: caption
# files (json3, WebVTT, SubRip, plain text) read into timed words, a model's
# punctuation laid onto the words said, and timed words cut into numbered
# sentences (docs/design/transcript.md of rReport, kept in docs/archive).
rr_add_module(transcript
    SOURCES
        captions.cpp
        cues.cpp
        json3.cpp
        projection.cpp
        sentences.cpp
        srt.cpp
        transcript.cpp
        vtt.cpp
    PUBLIC_DEPS
        rr::core
    PRIVATE_DEPS
        rr::json
        rr::text)
