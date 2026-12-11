"""The store's controlled vocabularies: one Python enum per Postgres enum.

Each holds exactly the values of the enum type of the same name in the schema
(migrations/versions/*.up.sql), in the same order, which the drift test checks
(tests/test_schema.py). The labels' own enum is alfred.core.labels.
"""

from __future__ import annotations

import enum

__all__ = [
    "ArtifactKind",
    "Assigner",
    "BudgetClass",
    "CallOutcome",
    "CaptureVia",
    "Engine",
    "EntityType",
    "FactKind",
    "FactStatus",
    "Modality",
    "NodeKind",
    "Operation",
    "PropositionKind",
    "RelationStatus",
    "RelationType",
    "SourceKind",
    "SourceStatus",
    "Stance",
    "ValueType",
    "VerdictValue",
]


class NodeKind(enum.StrEnum):
    """What a vertex of the graph is."""

    USER = "user"
    SOURCE = "source"
    ENTITY = "entity"
    PROPOSITION = "proposition"
    USER_FACT = "user_fact"
    DECISION = "decision"


class SourceKind(enum.StrEnum):
    """What was captured."""

    WEB = "web"
    PDF = "pdf"
    EPUB = "epub"
    DOCUMENT = "document"
    YOUTUBE = "youtube"
    SHORT_VIDEO = "short_video"
    PODCAST = "podcast"
    VOICE_NOTE = "voice_note"
    SCREENSHOT = "screenshot"
    NOTE = "note"
    CHAT = "chat"


class SourceStatus(enum.StrEnum):
    """Where a source is in ingestion."""

    CAPTURED = "captured"
    INGESTING = "ingesting"
    READY = "ready"
    FAILED = "failed"


class CaptureVia(enum.StrEnum):
    """How it was captured."""

    SHORTCUT = "shortcut"
    PWA = "pwa"
    EXTENSION = "extension"
    VOICE = "voice"


class ArtifactKind(enum.StrEnum):
    """What a file made from a source is."""

    ORIGINAL = "original"
    AUDIO = "audio"
    CAPTIONS = "captions"
    TRANSCRIPT = "transcript"
    MARKDOWN = "markdown"
    KEYFRAME = "keyframe"
    OCR = "ocr"


class EntityType(enum.StrEnum):
    """The six kinds of entity of ontology v1 (docs/plan.md, §5.2)."""

    PERSON = "person"
    CONCEPT = "concept"
    WORK = "work"
    ORGANIZATION = "organization"
    TOOL_METHOD = "tool_method"
    PLACE_EVENT = "place_event"


class Assigner(enum.StrEnum):
    """Who assigned a mention to its entity."""

    EXACT = "exact"
    AUTO = "auto"
    LLM = "llm"
    USER = "user"


class PropositionKind(enum.StrEnum):
    """What kind of claim a proposition is."""

    FACTUAL = "factual"
    CAUSAL = "causal"
    NORMATIVE = "normative"
    PREDICTION = "prediction"
    DEFINITION = "definition"
    RECOMMENDATION = "recommendation"
    ANECDOTE = "anecdote"
    OPINION = "opinion"


class Stance(enum.StrEnum):
    """What a speaker does with a proposition."""

    ASSERTS = "asserts"
    DENIES = "denies"
    REPORTS = "reports"
    QUESTIONS = "questions"


class Modality(enum.StrEnum):
    """How firmly it is said."""

    ASSERTED = "asserted"
    HEDGED = "hedged"
    REPORTED = "reported"
    QUESTIONED = "questioned"


class VerdictValue(enum.StrEnum):
    """What research concluded about a proposition."""

    SUPPORTED = "supported"
    CONTESTED = "contested"
    UNSUPPORTED = "unsupported"
    UNVERIFIABLE = "unverifiable"


class ValueType(enum.StrEnum):
    """The type of a predicate's values."""

    TEXT = "text"
    NUMBER = "number"
    TIME = "time"
    NODE = "node"


class RelationType(enum.StrEnum):
    """The seven relations of ontology v1 (docs/plan.md, §5.2)."""

    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    REFINES = "refines"
    APPLIED_TO = "applied_to"
    MENTAL_MODEL_OF = "mental_model_of"
    ABOUT = "about"
    AUTHORED_BY = "authored_by"


class RelationStatus(enum.StrEnum):
    """Whether a relation is believed."""

    PROPOSED = "proposed"
    ACTIVE = "active"
    REJECTED = "rejected"


class FactKind(enum.StrEnum):
    """What a fact about the user is about."""

    GOAL = "goal"
    PROJECT = "project"
    VALUE = "value"
    PREFERENCE = "preference"
    HABIT = "habit"
    CONSTRAINT = "constraint"
    RELATIONSHIP = "relationship"
    STATE = "state"
    SKILL = "skill"
    HARDWARE = "hardware"
    BIOGRAPHY = "biography"


class FactStatus(enum.StrEnum):
    """Whether a user fact is in use."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class Operation(enum.StrEnum):
    """A correction the ops log records."""

    MERGE = "merge"
    SPLIT = "split"
    CORRECT = "correct"
    REJECT = "reject"
    CONFIRM = "confirm"
    LABEL = "label"


# ---- the model gateway (m0002) --------------------------------------------------------------


class BudgetClass(enum.StrEnum):
    """How much thought a request may take (docs/plan.md, §6.3), from least to most."""

    REFLEX = "reflex"  # voice turns, acknowledgements, routing: no thinking, one sample
    NORMAL = "normal"  # chat and digests
    DEEP = "deep"  # lenses, decisions, code: thinking, a critique pass
    MAX = "max"  # overnight: votes, drafts and fusion


class Engine(enum.StrEnum):
    """Which engine answers: the one on the box, or the hosted one."""

    LOCAL = "local"
    HOSTED = "hosted"


class CallOutcome(enum.StrEnum):
    """How a model call ended."""

    ANSWERED = "answered"
    REFUSED = "refused"  # the gateway would not send it: a privacy lock, a budget
    FAILED = "failed"  # the engine erred, or answered with what is not an answer
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"  # the caller went away: a barge-in, a cancelled run
