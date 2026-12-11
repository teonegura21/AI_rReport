// alfred_native — Alfred's trust layer, from Python (nanobind).
//
// Why this exists
//   Alfred runs in Python, and the checks it must never get wrong run here, in
//   the C++ that rReport fuzzed and mutation-tested: whether a model's cited
//   answer holds against the evidence it cites (rr/grounding), on text made
//   comparable (rr/text), and the BLAKE3 hashes that address the vault
//   (rr/core). This file is only the boundary: it converts arguments and
//   results, checks the arguments the C++ would assert on, and releases the
//   GIL. Every rule lives in the C++ it calls.
//
// The rules of the boundary
//   * Offsets are code points. C++ counts UTF-8 bytes, Python indexes a str by
//     code point, so every span is converted as it crosses, both ways:
//     text[span.begin:span.end] is the span's text, and no byte offset ever
//     reaches Python. The types enforce it: what Python receives holds Span,
//     the code point span of this file, never rr::text::Span. (Alfred's API
//     turns code points into the UTF-16 units a browser counts.)
//   * A bad argument raises ValueError here. The C++ asserts its contracts,
//     and a broken assertion aborts the process: never how Python should
//     learn of a bad argument.
//   * An error the C++ returns (rr::Result) raises alfred_native.Error, with
//     its class ("invalid_argument") as `code`.
//   * Results are read-only values. Every call releases the GIL while the C++
//     works: arguments are converted before, results after. A list of texts is
//     copied first, since another thread could replace its items meanwhile.
//   * A str that UTF-8 cannot hold (a lone surrogate) is refused before
//     anything runs, with TypeError: nanobind finds no overload it converts to.
//   * Bytes arrive through the buffer protocol, as hashlib takes them: any
//     object that exports a contiguous buffer, read in place, never copied.
//
// Thread-safety: every function is pure, a CitedText never changes, and a
//   Blake3 takes its own lock for each call, so threads may share one.
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <format>
#include <mutex>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <nanobind/nanobind.h>
#include <nanobind/operators.h>
#include <nanobind/stl/optional.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/string_view.h>
#include <nanobind/stl/vector.h>

#include <rr/core/error.hpp>
#include <rr/core/hash.hpp>
#include <rr/core/result.hpp>
#include <rr/grounding/checks.hpp>
#include <rr/grounding/cited.hpp>
#include <rr/text/entities.hpp>
#include <rr/text/numbers.hpp>
#include <rr/text/sentences.hpp>
#include <rr/text/span.hpp>
#include <rr/text/unicode.hpp>

namespace nb = nanobind;

namespace alfred_native {
namespace {

namespace grounding = rr::grounding;
namespace text = rr::text;

using nb::literals::operator""_a;

// ---- errors ------------------------------------------------------------------

// An error the C++ returned, on its way to Python as alfred_native.Error.
class NativeError : public std::runtime_error {
public:
    explicit NativeError(const rr::Error& error)
        : std::runtime_error(error.describe())
        , code_(error.code()) {}

    [[nodiscard]] rr::Errc code() const noexcept { return code_; }

private:
    rr::Errc code_;
};

// The value of `result`, which it consumes, or its error raised.
template <typename T>
T value_of(rr::Result<T> result) {
    if (!result.has_value()) {
        throw NativeError(result.error());
    }
    return std::move(*result);
}

// Raises a NativeError as alfred_native.Error(code, description). The class
// is Python's own (alfred_native/_errors.py), so that it is typed and pickles.
void translate(const std::exception_ptr& thrown, void* /*payload*/) {
    try {
        std::rethrow_exception(thrown);
    } catch (const NativeError& error) {
        try {
            const nb::object type = nb::module_::import_("alfred_native._errors").attr("Error");
            const nb::object raised = type(rr::to_string(error.code()), error.what());
            PyErr_SetObject(type.ptr(), raised.ptr());
        } catch (nb::python_error& failure) {
            failure.restore();  // the class could not be imported: raise why
        }
    }
}

// ---- offsets -----------------------------------------------------------------

// A span of a Python str: the code points [begin, end).
struct Span {
    std::size_t begin = 0;
    std::size_t end = 0;

    friend bool operator==(const Span&, const Span&) = default;
};

bool is_ascii(char byte) noexcept {
    return static_cast<unsigned char>(byte) < 0x80U;
}

// Whether `byte` continues a UTF-8 code point rather than beginning one.
bool continues(char byte) noexcept {
    return (static_cast<unsigned char>(byte) & 0xC0U) == 0x80U;
}

// Where each code point of a text begins, to turn its byte offsets into code
// point indices and back. Text from Python is valid UTF-8, so a code point
// begins at every byte that does not continue one. ASCII text, each byte a
// code point, needs no table.
class Offsets {
public:
    explicit Offsets(std::string_view utf8) : bytes_(utf8.size()) {
        if (std::ranges::all_of(utf8, is_ascii)) {
            return;
        }
        starts_.reserve(utf8.size() + 1);
        for (std::size_t at = 0; at < utf8.size(); ++at) {
            if (!continues(utf8[at])) {
                starts_.push_back(at);
            }
        }
        starts_.push_back(utf8.size());
    }

    // The text's length in code points: len() of the str.
    [[nodiscard]] std::size_t length() const noexcept {
        return starts_.empty() ? bytes_ : starts_.size() - 1;
    }

    // `span`, which the C++ gave in bytes, in code points.
    [[nodiscard]] Span code_points(text::Span span) const {
        return Span{.begin = index_of(span.begin), .end = index_of(span.end)};
    }

    // `span`, which Python gave in code points, in bytes. ValueError for a
    // span that is not of the text.
    [[nodiscard]] text::Span bytes(Span span) const {
        if (span.begin > span.end || span.end > length()) {
            throw std::invalid_argument(std::format("the span [{}, {}) is not of a text of {} code points",
                                                    span.begin, span.end, length()));
        }
        return text::Span{.begin = byte_of(span.begin), .end = byte_of(span.end)};
    }

    // `within`, or the whole text, in bytes.
    [[nodiscard]] text::Span bytes(const std::optional<Span>& within) const {
        return within.has_value() ? bytes(*within) : text::Span{.begin = 0, .end = bytes_};
    }

private:
    [[nodiscard]] std::size_t index_of(std::size_t byte) const {
        if (starts_.empty()) {
            return byte;
        }
        const auto found = std::ranges::lower_bound(starts_, byte);
        if (found == starts_.end() || *found != byte) {
            throw NativeError(rr::Error{rr::Errc::internal,
                                        std::format("a span ends inside a code point, at byte {}", byte)});
        }
        return static_cast<std::size_t>(found - starts_.begin());
    }

    [[nodiscard]] std::size_t byte_of(std::size_t index) const {
        return starts_.empty() ? index : starts_[index];
    }

    std::size_t bytes_ = 0;
    std::vector<std::size_t> starts_{};  // where each code point begins, then the text's end; empty for ASCII
};

std::vector<Span> code_points_of(const Offsets& offsets, const std::vector<text::Span>& spans) {
    std::vector<Span> converted;
    converted.reserve(spans.size());
    for (const text::Span& span : spans) {
        converted.push_back(offsets.code_points(span));
    }
    return converted;
}

// ---- text --------------------------------------------------------------------

struct NumberMention {
    double value = 0.0;
    bool percent = false;
    bool ordinal = false;
    text::NumberForm form = text::NumberForm::digits;
    Span span{};
};

std::vector<NumberMention> mentions_of(const Offsets& offsets,
                                       const std::vector<text::NumberMention>& numbers) {
    std::vector<NumberMention> converted;
    converted.reserve(numbers.size());
    for (const text::NumberMention& number : numbers) {
        converted.push_back(NumberMention{.value = number.value,
                                          .percent = number.percent,
                                          .ordinal = number.ordinal,
                                          .form = number.form,
                                          .span = offsets.code_points(number.span)});
    }
    return converted;
}

// ---- grounding: cited text ---------------------------------------------------

struct Marker {
    grounding::Citation citation{};
    Span span{};
};

struct BadMarker {
    Span span{};
    std::string reason{};
};

struct CitingSentence {
    Span span{};
    std::vector<Marker> markers{};
};

struct Block {
    grounding::BlockKind kind = grounding::BlockKind::paragraph;
    Span span{};
    std::vector<CitingSentence> sentences{};
};

// A parsed text, its spans in code points. It keeps its text and the parse,
// to read any span of it without its markers.
class CitedText {
public:
    CitedText(std::string markdown, const grounding::CitationSyntax& syntax)
        : markdown_(std::move(markdown))
        , parsed_(grounding::parse_cited(markdown_, syntax))
        , offsets_(markdown_) {
        blocks_.reserve(parsed_.blocks.size());
        for (const grounding::Block& block : parsed_.blocks) {
            Block converted{.kind = block.kind, .span = offsets_.code_points(block.span)};
            for (const grounding::CitingSentence& sentence : block.sentences) {
                CitingSentence citing{.span = offsets_.code_points(sentence.span)};
                for (const grounding::Marker& marker : sentence.markers) {
                    citing.markers.push_back(
                        Marker{.citation = marker.citation, .span = offsets_.code_points(marker.span)});
                }
                converted.sentences.push_back(std::move(citing));
            }
            blocks_.push_back(std::move(converted));
        }
        bad_markers_.reserve(parsed_.bad_markers.size());
        for (const grounding::BadMarker& bad : parsed_.bad_markers) {
            bad_markers_.push_back(BadMarker{.span = offsets_.code_points(bad.span), .reason = bad.reason});
        }
    }

    [[nodiscard]] const std::string& markdown() const noexcept { return markdown_; }
    [[nodiscard]] const std::vector<Block>& blocks() const noexcept { return blocks_; }
    [[nodiscard]] const std::vector<BadMarker>& bad_markers() const noexcept { return bad_markers_; }
    [[nodiscard]] std::vector<grounding::Citation> cited() const { return parsed_.cited(); }

    [[nodiscard]] std::string without_markers(Span span) const {
        return grounding::without_markers(markdown_, parsed_, offsets_.bytes(span));
    }

private:
    std::string markdown_;
    grounding::CitedText parsed_;
    Offsets offsets_;
    std::vector<Block> blocks_{};
    std::vector<BadMarker> bad_markers_{};
};

CitedText parse_cited(std::string markdown, std::string letters) {
    const grounding::CitationSyntax syntax{.letters = std::move(letters)};
    if (!grounding::well_formed(syntax)) {
        throw std::invalid_argument(std::format(
            "a text cites uppercase ASCII letters, each once, at least one: not \"{}\"", syntax.letters));
    }
    return CitedText{std::move(markdown), syntax};
}

// ---- grounding: checks -------------------------------------------------------

struct QuoteMatch {
    bool verbatim = false;
    double identity = 0.0;
    Span source{};
    grounding::TextQuote selector{};
    bool close = false;  // grounding::QuoteMatch::close(), so that its rule stays in the C++
};

QuoteMatch match_quote(std::string_view quote, std::string_view source, std::size_t context) {
    const grounding::QuoteMatch match = grounding::match_quote(quote, source, context);
    return QuoteMatch{.verbatim = match.verbatim,
                      .identity = match.identity,
                      .source = Offsets{source}.code_points(match.source),
                      .selector = match.selector,
                      .close = match.close()};
}

// The texts, as the C++ reads them. They point into `texts`, which must outlive them.
std::vector<std::string_view> views_of(const std::vector<std::string>& texts) {
    return {texts.begin(), texts.end()};
}

// ---- hashing -----------------------------------------------------------------

// The bytes of a Python object that exports a contiguous buffer (bytes,
// bytearray, memoryview, mmap), held for as long as this lives: the buffer
// protocol, as hashlib uses it. While the export lasts, the exporter keeps its
// memory where it is (a bytearray refuses to resize), so the bytes may be read
// with the GIL released; taking and releasing the export needs the GIL.
class BufferView {
public:
    explicit BufferView(nb::handle object) {
        if (PyObject_GetBuffer(object.ptr(), &view_, PyBUF_SIMPLE) != 0) {
            throw nb::python_error();  // TypeError for a str, BufferError for a strided view
        }
    }

    ~BufferView() { PyBuffer_Release(&view_); }

    BufferView(const BufferView&) = delete;
    BufferView& operator=(const BufferView&) = delete;
    BufferView(BufferView&&) = delete;
    BufferView& operator=(BufferView&&) = delete;

    [[nodiscard]] std::span<const std::byte> bytes() const noexcept {
        return {static_cast<const std::byte*>(view_.buf), static_cast<std::size_t>(view_.len)};
    }

private:
    Py_buffer view_{};
};

// A BLAKE3 hasher threads may share. Each call takes the hasher's lock, and the
// binding makes every call with the GIL released, so a thread hashing a large
// buffer never holds up the others' Python, and no two threads touch the state
// at once. Nobody waits for this lock while holding the GIL, so the two locks
// cannot deadlock.
class Blake3 {
public:
    void update(std::span<const std::byte> data) {
        const std::scoped_lock lock{mutex_};
        hasher_.update(data);
    }

    // Does not end the hash: rr::Blake3Hasher::finalize() leaves the state as it was.
    [[nodiscard]] rr::Blake3Digest digest() const {
        const std::scoped_lock lock{mutex_};
        return hasher_.finalize();
    }

private:
    mutable std::mutex mutex_;
    rr::Blake3Hasher hasher_;
};

// ---- the module --------------------------------------------------------------

constexpr auto kReleased = nb::call_guard<nb::gil_scoped_release>();

void bind_spans(nb::module_& module) {
    nb::class_<Span>(module, "Span",
                     "A span of a str, in code points: text[span.begin:span.end] is its text.")
        .def(
            "__init__",
            [](Span* self, std::size_t begin, std::size_t end) {
                if (begin > end) {
                    throw std::invalid_argument(
                        std::format("a span cannot end before it begins: [{}, {})", begin, end));
                }
                new (self) Span{.begin = begin, .end = end};
            },
            "begin"_a, "end"_a)
        .def_ro("begin", &Span::begin, "The first code point.")
        .def_ro("end", &Span::end, "One past the last code point.")
        .def(nb::self == nb::self)  // NOLINT(misc-redundant-expression): nanobind's way to bind ==
        .def("__hash__", [](const Span& span) { return nb::hash(nb::make_tuple(span.begin, span.end)); })
        .def("__repr__", [](const Span& span) { return std::format("Span({}, {})", span.begin, span.end); });
}

void bind_text(nb::module_& module) {
    nb::enum_<text::NumberForm>(module, "NumberForm", "How a number is written.")
        .value("digits", text::NumberForm::digits, R"("37", "1,234", "21st")")
        .value("words", text::NumberForm::words, R"("thirty-seven", "third")")
        .value("mixed", text::NumberForm::mixed, R"("1.5 million", "5 thousand")");

    nb::class_<NumberMention>(module, "NumberMention", "A number a text states, by value.")
        .def_ro("value", &NumberMention::value, "Its value; a percentage's is its count (37% is 37).")
        .def_ro("percent", &NumberMention::percent)
        .def_ro("ordinal", &NumberMention::ordinal)
        .def_ro("form", &NumberMention::form)
        .def_ro("span", &NumberMention::span)
        .def("__repr__", [](const NumberMention& number) {
            return std::format("NumberMention({}{}{}, Span({}, {}))", number.value, number.percent ? "%" : "",
                               number.ordinal ? ", ordinal" : "", number.span.begin, number.span.end);
        });

    module.def(
        "nfc", [](std::string_view input) { return value_of(text::nfc(input)); }, "text"_a, kReleased,
        "The canonical form a text is kept in (Unicode NFC).");
    module.def(
        "fold", [](std::string_view input) { return value_of(text::fold(input)); }, "text"_a, kReleased,
        "The form texts are compared in: ligatures decomposed, case folded, accents removed, apostrophes "
        "straight.");
    module.def(
        "sentences",
        [](std::string_view input) { return code_points_of(Offsets{input}, text::sentences(input)); },
        "text"_a, kReleased, "The sentences of a text, in order.");
    module.def(
        "numbers", [](std::string_view input) { return mentions_of(Offsets{input}, text::numbers(input)); },
        "text"_a, kReleased, "The numbers a text states, in digits or in words, by value, in order.");
    module.def(
        "names", [](std::string_view input) { return code_points_of(Offsets{input}, text::names(input)); },
        "text"_a, kReleased, R"(The names a text gives ("Marie Curie", "NASA"), in order.)");
}

void bind_cited(nb::module_& module) {
    nb::class_<grounding::Citation>(
        module, "Citation", "What a marker cites: the letter of the kind of item, and its number (S12).")
        .def_ro("letter", &grounding::Citation::letter)
        .def_ro("number", &grounding::Citation::number)
        .def("__str__", &grounding::Citation::str)
        .def("__repr__",
             [](const grounding::Citation& citation) {
                 return std::format("Citation('{}', {})", citation.letter, citation.number);
             })
        .def(nb::self == nb::self)  // NOLINT(misc-redundant-expression): nanobind's way to bind ==
        .def(nb::self < nb::self)   // NOLINT(misc-redundant-expression): nanobind's way to bind <
        .def("__hash__", [](const grounding::Citation& citation) {
            return nb::hash(nb::make_tuple(citation.letter, citation.number));
        });

    nb::enum_<grounding::BlockKind>(module, "BlockKind", "What a block of Markdown is.")
        .value("heading", grounding::BlockKind::heading)
        .value("paragraph", grounding::BlockKind::paragraph)
        .value("list_item", grounding::BlockKind::list_item)
        .value("quote", grounding::BlockKind::quote)
        .value("code", grounding::BlockKind::code);

    nb::class_<Marker>(module, "Marker", "A citation marker, \"[S12]\", and where it is.")
        .def_ro("citation", &Marker::citation)
        .def_ro("span", &Marker::span);
    nb::class_<BadMarker>(module, "BadMarker", "A citation that is no marker, and what to write instead.")
        .def_ro("span", &BadMarker::span)
        .def_ro("reason", &BadMarker::reason);
    nb::class_<CitingSentence>(module, "CitingSentence", "A sentence, and the markers that end it.")
        .def_ro("span", &CitingSentence::span)
        .def_ro("markers", &CitingSentence::markers);
    nb::class_<Block>(module, "Block", "A block of Markdown, and its sentences (none in code).")
        .def_ro("kind", &Block::kind)
        .def_ro("span", &Block::span)
        .def_ro("sentences", &Block::sentences);

    nb::class_<CitedText>(module, "CitedText",
                          "A model's cited prose, parsed: its blocks, sentences and markers.")
        .def_prop_ro("markdown", &CitedText::markdown, "The text that was parsed.")
        .def_prop_ro("blocks", &CitedText::blocks)
        .def_prop_ro("bad_markers", &CitedText::bad_markers)
        .def("cited", &CitedText::cited, "Every item cited, once, in the order first cited.")
        .def("without_markers", &CitedText::without_markers, "span"_a, kReleased,
             "The text of a span without its markers and the spaces before them: what a reader sees.");

    module.def(
        "parse_cited", &parse_cited, "markdown"_a, "letters"_a = "SPE", kReleased,
        "The blocks, sentences and markers of a model's cited prose. `letters` are the kinds of item it may "
        "cite: segments, propositions and entities by default.");
    module.def(
        "inline_code",
        [](std::string_view markdown, const std::optional<Span>& within) {
            const Offsets offsets{markdown};
            return code_points_of(offsets, grounding::inline_code(markdown, offsets.bytes(within)));
        },
        "markdown"_a, "within"_a = nb::none(), kReleased,
        "The inline code of a text, or of a span of it: where nothing is a marker.");
}

void bind_checks(nb::module_& module) {
    module.attr("HELD_QUOTATION_WORDS") = grounding::kHeldQuotationWords;
    module.attr("CLOSE_IDENTITY") = grounding::kCloseIdentity;

    nb::class_<grounding::TextQuote>(
        module, "TextQuote", "A W3C TextQuoteSelector: a place's exact words, with the text either side.")
        .def_ro("exact", &grounding::TextQuote::exact)
        .def_ro("prefix", &grounding::TextQuote::prefix)
        .def_ro("suffix", &grounding::TextQuote::suffix)
        .def(nb::self == nb::self)  // NOLINT(misc-redundant-expression): nanobind's way to bind ==
        .def("__repr__", [](const grounding::TextQuote& quote) {
            // Python quotes the strings: its repr is what a repr shows.
            return nb::str("TextQuote(prefix={!r}, exact={!r}, suffix={!r})")
                .format(quote.prefix, quote.exact, quote.suffix);
        });

    nb::class_<QuoteMatch>(module, "QuoteMatch", "Where a quote is in a source, and how faithfully.")
        .def_ro("verbatim", &QuoteMatch::verbatim, "Every term of the quote, in order, with no edit.")
        .def_ro("identity", &QuoteMatch::identity, "The share of the quote's terms matched.")
        .def_ro("source", &QuoteMatch::source, "Where in the source it aligned; empty when nothing did.")
        .def_ro("selector", &QuoteMatch::selector, "The source's words there, in context.")
        .def(
            "close", [](const QuoteMatch& match) { return match.close; },
            "Whether the source's words are close enough to offer as the fix.");

    module.def(
        "quotations",
        [](std::string_view markdown, const std::optional<Span>& within) {
            const Offsets offsets{markdown};
            return code_points_of(offsets, grounding::quotations(markdown, offsets.bytes(within)));
        },
        "markdown"_a, "within"_a = nb::none(), kReleased,
        "The quotations of a text, or of a block or sentence of it: the spans between their quote marks.");
    module.def("held_quotation", &grounding::held_quotation, "quoted"_a, kReleased,
               "Whether a quotation is held to the evidence: it has HELD_QUOTATION_WORDS terms or more.");
    module.def("quotation_parts", &grounding::quotation_parts, "quoted"_a, kReleased,
               "The parts of a quotation, cut at each ellipsis, empty ones too.");
    module.def(
        "quote_selector",
        [](std::string_view source, Span span, std::size_t context) {
            return grounding::quote_selector(source, Offsets{source}.bytes(span), context);
        },
        "text"_a, "span"_a, "context"_a = 32, kReleased,
        "The selector of a span of a text, with up to `context` code points either side.");
    module.def("match_quote", &match_quote, "quote"_a, "source"_a, "context"_a = 32, kReleased,
               "Where a quote is closest in a source, and its selector.");
    module.def(
        "unsupported_numbers",
        [](std::string_view sentence, const std::vector<std::string>& evidence) {
            const std::vector<std::string_view> views = views_of(evidence);
            return mentions_of(Offsets{sentence}, grounding::unsupported_numbers(sentence, views));
        },
        "sentence"_a, "evidence"_a, kReleased,
        "The numbers a sentence states that no evidence states, by value and unit. A bare \"one\" is not "
        "held.");
    module.def(
        "unsupported_names",
        [](std::string_view sentence, const std::vector<std::string>& evidence) {
            const std::vector<std::string_view> views = views_of(evidence);
            return code_points_of(Offsets{sentence}, grounding::unsupported_names(sentence, views));
        },
        "sentence"_a, "evidence"_a, kReleased,
        "The names a sentence gives that no evidence mentions, whole or by its last word.");
}

void bind_hashing(nb::module_& module) {
    nb::class_<Blake3>(module, "Blake3",
                       "BLAKE3, fed as hashlib's hashers are: update() as the bytes come, then hexdigest(). "
                       "A digest does not end the hash: more may be added after it.")
        .def(nb::init<>())
        .def(
            "update",
            [](Blake3& self, nb::handle data) {
                const BufferView view{data};  // declared first, so destroyed last: once the GIL is back
                const nb::gil_scoped_release released;
                self.update(view.bytes());
            },
            nb::sig("def update(self, data: collections.abc.Buffer, /) -> None"),
            "Add the bytes of any contiguous buffer: bytes, bytearray, memoryview, mmap. "
            "Not a str: encode it first.")
        .def(
            "digest",
            [](const Blake3& self) {
                const rr::Blake3Digest digest = [&self] {
                    const nb::gil_scoped_release released;
                    return self.digest();
                }();
                // A Python object, so made only now, with the GIL back.
                return nb::bytes(digest.bytes().data(), digest.bytes().size());
            },
            "The 32-byte digest of everything added so far.")
        .def(
            "hexdigest", [](const Blake3& self) { return self.digest().hex(); }, kReleased,
            "The digest as 64 lowercase hex characters: a vault address.");
}

// Raising alfred_native.Error runs through translate(), which no bound call
// reaches on valid input yet: this lets the boundary's tests reach it.
void bind_errors(nb::module_& module) {
    module.def(
        "_raise_error",
        [](std::string_view code, const std::string& message) {
            const std::optional<rr::Errc> errc = rr::errc_from_string(code);
            if (!errc.has_value()) {
                throw std::invalid_argument(std::format("no error class is called \"{}\"", code));
            }
            throw NativeError(rr::Error{*errc, message});
        },
        "code"_a, "message"_a,
        "Raises alfred_native.Error with this class and message: for the boundary's tests.");
}

}  // namespace
}  // namespace alfred_native

NB_MODULE(_native, module) {
    module.doc() = "Alfred's trust layer: rReport's fuzzed and mutation-tested C++. Use alfred_native.";
    nb::register_exception_translator(alfred_native::translate);
    alfred_native::bind_spans(module);
    alfred_native::bind_text(module);
    alfred_native::bind_cited(module);
    alfred_native::bind_checks(module);
    alfred_native::bind_hashing(module);
    alfred_native::bind_errors(module);
}
