# ADR-A005: Citations verified by code and by an entailment model, anchored by W3C selectors

- Status: Accepted (the code checks built in A1; entailment in A5)
- Date: 2026-12-09
- Supersedes: ADR-0006 (citation markers) and ADR-0009 (timeline anchors), generalised

## Context

Every factual sentence Alfred writes must trace to its evidence. rReport did
this for one video: `[A#]` markers on atoms, checked by its Fidelity Ledger,
anchored to the timeline. Alfred cites many kinds of item (segments,
propositions, entities) from many kinds of source (pages, papers, books,
videos), and a browser must find each quote again.

## Decision

- Answers end their factual sentences with **markers**, `[S3][P7]`, naming
  the items of their context pack. A fuzzed C++ parser reads them exactly,
  never a model (`rr_grounding`, A1). A citation that is no marker comes back
  with what to write instead.
- **Code checks what needs no judgement** (rr/grounding/checks.hpp):
  - quotations are verbatim, word for word, folded, part by part at
    ellipses;
  - numbers agree by value and unit;
  - names are present.
- **An entailment model judges what does**: whether the cited evidence
  supports the sentence.
- **Models write quotes, never offsets.** Code finds each quote and anchors
  it with a W3C TextQuoteSelector, with its context counted in code points.
- A failure goes to a repair round. If it still fails, the sentence is cut or
  marked unverified. **Quote yield** (the share of quotes that verify) is
  tracked, since cutting alone would make "every quote verified" meaningless.

## Consequences

- The parser and the checks are the trust layer, held by:
  - 60 unit tests;
  - 2 fuzz targets, whose invariants include that every span ends on a code
    point boundary;
  - 65 mutants, each killed.
- Offsets cross into Python as code points (ADR-A001), and into the browser
  as UTF-16 units.

## Alternatives considered

- **A provider's citation feature.** Rejected: it locks Alfred to one
  provider and cannot be combined with structured output.
- **Offsets written by the model.** Rejected: models invent them.
