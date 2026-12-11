"""The tables, as SQLAlchemy Core sees them: what queries are built from.

The schema itself is the SQL of the migrations (migrations/versions/*.sql),
which is what a reviewer reads; these mirror it, table for table and column
for column, and tests/test_schema.py fails the moment the two disagree.

A column the database fills is marked ``FetchedValue``: a default, a parent's
label copied in by a trigger (m0001's "<table>_takes_parents_labels"), or what
the hosted audit's admission fills in (m0002's "hosted_audit_admits"). Leave
such columns out of an INSERT; the database knows better than the caller.
"""

from __future__ import annotations

import enum
import typing

import sqlalchemy as sa
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy.dialects import postgresql

from alfred.core.labels import Label
from alfred.store.vocabulary import (
    ArtifactKind,
    Assigner,
    BudgetClass,
    CallOutcome,
    CaptureVia,
    Engine,
    EntityType,
    FactKind,
    FactStatus,
    Modality,
    NodeKind,
    Operation,
    PropositionKind,
    RelationStatus,
    RelationType,
    SourceKind,
    SourceStatus,
    Stance,
    ValueType,
    VerdictValue,
)

__all__ = [
    "artifact",
    "assertion",
    "attribute",
    "attribute_evidence",
    "call_memo",
    "capture",
    "context_pack",
    "context_pack_item",
    "decision",
    "declassification",
    "embedding_model",
    "entity",
    "entity_alias",
    "entity_embedding",
    "hosted_audit",
    "hosted_switch",
    "mention",
    "metadata",
    "model_call",
    "node",
    "ops_log",
    "predicate",
    "proposition",
    "proposition_embedding",
    "relation",
    "relation_evidence",
    "segment",
    "segment_embedding",
    "source",
    "source_identifier",
    "user_fact",
    "user_fact_evidence",
    "verdict",
    "verdict_evidence",
]

metadata = sa.MetaData()


def _values(members: type[enum.Enum]) -> list[str]:
    """Return an enum's values, which the store keeps, rather than its names, which SQLAlchemy would."""
    return [member.value for member in members]


def _enum[E: enum.Enum](members: type[E], name: str) -> sa.types.TypeEngine[E]:
    """Return the Postgres enum type ``name``, read and written as the Python enum ``members``, by value.

    Typed as the enum's own engine, so that its columns are typed too: a
    column of it reads back as ``E``, not as an unknown.
    """
    native = postgresql.ENUM(members, name=name, create_type=False, values_callable=_values)  # the migrations make it
    return typing.cast("sa.types.TypeEngine[E]", native)


LABEL = _enum(Label, "label")
NODE_KIND = _enum(NodeKind, "node_kind")
_TIME = sa.DateTime(timezone=True)
_DATABASE_FILLS = sa.FetchedValue()


def _id() -> sa.Column[typing.Any]:
    return sa.Column("id", sa.Uuid, primary_key=True)


def _label(*, default: bool = True) -> sa.Column[typing.Any]:
    """Return the row's own label: defaulted (to public, then raised by triggers), or the caller's."""
    return sa.Column("label", LABEL, nullable=False, server_default=_DATABASE_FILLS if default else None)


def _copied_label(name: str, *, nullable: bool = False) -> sa.Column[typing.Any]:
    """Return a parent's label, copied in by a trigger and kept by a cascading foreign key."""
    return sa.Column(name, LABEL, nullable=nullable, server_default=_DATABASE_FILLS, server_onupdate=_DATABASE_FILLS)


def _node_kind() -> sa.Column[typing.Any]:
    """Return a facet's constant kind, part of its key to node."""
    return sa.Column("node_kind", NODE_KIND, nullable=False, server_default=_DATABASE_FILLS)


def _recorded_at() -> sa.Column[typing.Any]:
    return sa.Column("recorded_at", _TIME, nullable=False, server_default=_DATABASE_FILLS)


def _expired_at() -> sa.Column[typing.Any]:
    return sa.Column("expired_at", _TIME)


def _embedding(name: str, parent: str) -> sa.Table:
    return sa.Table(
        name,
        metadata,
        sa.Column(f"{parent}_id", sa.Uuid, primary_key=True),
        sa.Column("model_id", sa.SmallInteger, primary_key=True),
        sa.Column("dims", sa.SmallInteger, nullable=False, server_default=_DATABASE_FILLS),
        _copied_label("label"),
        sa.Column("vec", HALFVEC(), nullable=False),
    )


def _link(name: str, supported: str, cited: str) -> sa.Table:
    return sa.Table(
        name,
        metadata,
        sa.Column(f"{supported}_id", sa.Uuid, primary_key=True),
        sa.Column(f"{cited}_id", sa.Uuid, primary_key=True),
    )


# ---- nodes ---------------------------------------------------------------------------

node = sa.Table(
    "node",
    metadata,
    _id(),
    sa.Column("kind", NODE_KIND, nullable=False),
    _label(default=False),
    _recorded_at(),
)

# ---- T1: sources and what was made of them ---------------------------------------------

source = sa.Table(
    "source",
    metadata,
    _id(),
    _node_kind(),
    _label(default=False),
    sa.Column("kind", _enum(SourceKind, "source_kind"), nullable=False),
    sa.Column("uri", sa.Text),
    sa.Column("canonical_uri", sa.Text),
    sa.Column("title", sa.Text),
    sa.Column("authors", postgresql.ARRAY(sa.Text), nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("published_at", _TIME),
    sa.Column("status", _enum(SourceStatus, "source_status"), nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("original_key", sa.Text),
    _recorded_at(),
)

source_identifier = sa.Table(
    "source_identifier",
    metadata,
    sa.Column("scheme", sa.Text, primary_key=True),
    sa.Column("value", sa.Text, primary_key=True),
    sa.Column("source_id", sa.Uuid, nullable=False),
    _copied_label("label"),
)

capture = sa.Table(
    "capture",
    metadata,
    _id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    _copied_label("source_label"),
    sa.Column("via", _enum(CaptureVia, "capture_via"), nullable=False),
    sa.Column("device", sa.Text, nullable=False),
    sa.Column("instruction", sa.Text),
    sa.Column("captured_at", _TIME, nullable=False),
    _label(),
    _recorded_at(),
)

artifact = sa.Table(
    "artifact",
    metadata,
    _id(),
    sa.Column("source_id", sa.Uuid, nullable=False),
    _copied_label("source_label"),
    sa.Column("kind", _enum(ArtifactKind, "artifact_kind"), nullable=False),
    sa.Column("vault_key", sa.Text, nullable=False),
    sa.Column("mime", sa.Text, nullable=False),
    sa.Column("size", sa.BigInteger, nullable=False),
    sa.Column("produced_by", sa.Text, nullable=False),
    _label(),
    _recorded_at(),
)

segment = sa.Table(
    "segment",
    metadata,
    _id(),
    sa.Column("artifact_id", sa.Uuid, nullable=False),
    _copied_label("artifact_label"),
    sa.Column("ordinal", sa.Integer, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("tsv", postgresql.TSVECTOR, sa.Computed("to_tsvector('english', text)", persisted=True), nullable=False),
    sa.Column("position_start", sa.Integer, nullable=False),
    sa.Column("position_end", sa.Integer, nullable=False),
    sa.Column("quote_prefix", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("quote_suffix", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("media_start", sa.Numeric(12, 3)),
    sa.Column("media_end", sa.Numeric(12, 3)),
    sa.Column("page", sa.Integer),
    sa.Column("speaker", sa.Text),
    _label(),
    _recorded_at(),
    _expired_at(),
)

embedding_model = sa.Table(
    "embedding_model",
    metadata,
    sa.Column("id", sa.SmallInteger, sa.Identity(always=True), primary_key=True),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("dims", sa.SmallInteger, nullable=False),
    _recorded_at(),
    sa.Column("retired_at", _TIME),
)

# ---- T2: the graph -----------------------------------------------------------------------

entity = sa.Table(
    "entity",
    metadata,
    _id(),
    _node_kind(),
    _label(default=False),
    sa.Column("type", _enum(EntityType, "entity_type"), nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("description", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("wikidata_qid", sa.Text),
    sa.Column("salience", sa.REAL, nullable=False, server_default=_DATABASE_FILLS),
    _recorded_at(),
    _expired_at(),
)

entity_alias = sa.Table(
    "entity_alias",
    metadata,
    sa.Column("entity_id", sa.Uuid, primary_key=True),
    _copied_label("entity_label"),
    sa.Column("alias", sa.Text, primary_key=True),
    sa.Column("folded", sa.Text, nullable=False),
    _label(),
)

mention = sa.Table(
    "mention",
    metadata,
    _id(),
    sa.Column("segment_id", sa.Uuid, nullable=False),
    _copied_label("segment_label"),
    sa.Column("surface", sa.Text, nullable=False),
    sa.Column("span_start", sa.Integer, nullable=False),
    sa.Column("span_end", sa.Integer, nullable=False),
    sa.Column("entity_id", sa.Uuid),
    _copied_label("entity_label", nullable=True),
    sa.Column("assigned_by", _enum(Assigner, "assigner")),
    sa.Column("score", sa.REAL),
    _label(),
    _recorded_at(),
    _expired_at(),
)

proposition = sa.Table(
    "proposition",
    metadata,
    _id(),
    _node_kind(),
    _label(default=False),
    sa.Column("kind", _enum(PropositionKind, "proposition_kind"), nullable=False),
    sa.Column("statement", sa.Text, nullable=False),
    sa.Column(
        "tsv", postgresql.TSVECTOR, sa.Computed("to_tsvector('english', statement)", persisted=True), nullable=False
    ),
    _recorded_at(),
    _expired_at(),
)

assertion = sa.Table(
    "assertion",
    metadata,
    _id(),
    sa.Column("proposition_id", sa.Uuid, nullable=False),
    _copied_label("proposition_label"),
    sa.Column("speaker_id", sa.Uuid, nullable=False),
    sa.Column("speaker_kind", NODE_KIND, nullable=False, server_default=_DATABASE_FILLS),
    _copied_label("speaker_label"),
    sa.Column("segment_id", sa.Uuid, nullable=False),
    _copied_label("segment_label"),
    sa.Column("quote_exact", sa.Text, nullable=False),
    sa.Column("quote_prefix", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("quote_suffix", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("quote_start", sa.Integer, nullable=False),
    sa.Column("quote_end", sa.Integer, nullable=False),
    sa.Column("stance", _enum(Stance, "stance"), nullable=False),
    sa.Column("modality", _enum(Modality, "modality"), nullable=False),
    sa.Column("asserted_at", _TIME),
    sa.Column("about_time", postgresql.TSTZRANGE),
    sa.Column("confidence", sa.REAL),
    _label(),
    _recorded_at(),
    _expired_at(),
)

verdict = sa.Table(
    "verdict",
    metadata,
    _id(),
    sa.Column("proposition_id", sa.Uuid, nullable=False),
    _copied_label("proposition_label"),
    sa.Column("value", _enum(VerdictValue, "verdict_value"), nullable=False),
    sa.Column("rationale", sa.Text, nullable=False),
    _label(),
    _recorded_at(),
)

verdict_evidence = _link("verdict_evidence", "verdict", "assertion")

VALUE_TYPE = _enum(ValueType, "value_type")

predicate = sa.Table(
    "predicate",
    metadata,
    sa.Column("name", sa.Text, primary_key=True),
    sa.Column("value_type", VALUE_TYPE, nullable=False),
    sa.Column("functional", sa.Boolean, nullable=False),
    sa.Column("description", sa.Text, nullable=False),
)

attribute = sa.Table(
    "attribute",
    metadata,
    _id(),
    sa.Column("subject_id", sa.Uuid, nullable=False),
    _copied_label("subject_label"),
    sa.Column("predicate", sa.Text, nullable=False),
    sa.Column("functional", sa.Boolean, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("value_type", VALUE_TYPE, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("value_text", sa.Text),
    sa.Column("value_number", sa.Double),
    sa.Column("value_time", _TIME),
    sa.Column("value_node_id", sa.Uuid),
    _copied_label("value_node_label", nullable=True),
    sa.Column("valid", postgresql.TSTZRANGE, nullable=False),
    _label(),
    _recorded_at(),
    _expired_at(),
)

attribute_evidence = _link("attribute_evidence", "attribute", "assertion")

relation = sa.Table(
    "relation",
    metadata,
    _id(),
    sa.Column("src_id", sa.Uuid, nullable=False),
    _copied_label("src_label"),
    sa.Column("dst_id", sa.Uuid, nullable=False),
    _copied_label("dst_label"),
    sa.Column("type", _enum(RelationType, "relation_type"), nullable=False),
    sa.Column("confidence", sa.REAL),
    sa.Column("status", _enum(RelationStatus, "relation_status"), nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("provenance", postgresql.JSONB, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("created_by", sa.Text, nullable=False),
    _label(),
    _recorded_at(),
    _expired_at(),
)

relation_evidence = _link("relation_evidence", "relation", "segment")

# ---- T3: the user model ----------------------------------------------------------------

user_fact = sa.Table(
    "user_fact",
    metadata,
    _id(),
    _node_kind(),
    _label(default=False),
    sa.Column("kind", _enum(FactKind, "fact_kind"), nullable=False),
    sa.Column("statement", sa.Text, nullable=False),
    sa.Column("confidence", sa.REAL, nullable=False),
    sa.Column("valid", postgresql.TSTZRANGE, nullable=False),
    sa.Column("review_at", _TIME),
    sa.Column("salience", sa.REAL, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("last_used_at", _TIME),
    sa.Column("status", _enum(FactStatus, "fact_status"), nullable=False, server_default=_DATABASE_FILLS),
    _recorded_at(),
    _expired_at(),
)

user_fact_evidence = _link("user_fact_evidence", "user_fact", "assertion")

decision = sa.Table(
    "decision",
    metadata,
    _id(),
    _node_kind(),
    _label(default=False),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("context", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("options", postgresql.JSONB, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("choice", sa.Text),
    sa.Column("rationale", sa.Text),
    sa.Column("expected_outcome", sa.Text),
    sa.Column("decided_at", _TIME),
    sa.Column("review_at", _TIME),
    sa.Column("outcome", sa.Text),
    sa.Column("lessons", sa.Text),
    _recorded_at(),
    _expired_at(),
)

# ---- embeddings ----------------------------------------------------------------------------

segment_embedding = _embedding("segment_embedding", "segment")
proposition_embedding = _embedding("proposition_embedding", "proposition")
entity_embedding = _embedding("entity_embedding", "entity")

# ---- the ops log -------------------------------------------------------------------------

ops_log = sa.Table(
    "ops_log",
    metadata,
    _id(),
    sa.Column("op", _enum(Operation, "operation"), nullable=False),
    sa.Column("target_hash", sa.Text, nullable=False),
    sa.Column("target_quote", postgresql.JSONB, nullable=False),
    sa.Column("payload", postgresql.JSONB, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("actor", sa.Text, nullable=False),
    _label(),
    _recorded_at(),
)

# ---- the model gateway (m0002) ---------------------------------------------------------------

BUDGET_CLASS = _enum(BudgetClass, "budget_class")
ENGINE = _enum(Engine, "engine")
_DOLLARS = sa.Numeric(12, 6)

declassification = sa.Table(
    "declassification",
    metadata,
    _id(),
    sa.Column("input_id", sa.Uuid, nullable=False),
    sa.Column("input_label", LABEL, nullable=False),
    sa.Column("spec", sa.Text, nullable=False),
    sa.Column("model", sa.Text, nullable=False),
    sa.Column("template", sa.Text, nullable=False),
    sa.Column("sensitive", sa.Boolean, nullable=False),
    sa.Column("user_allowed", sa.Boolean, nullable=False, server_default=_DATABASE_FILLS),
    _label(),
    _recorded_at(),
)

context_pack = sa.Table(
    "context_pack",
    metadata,
    _id(),
    sa.Column("budget", BUDGET_CLASS, nullable=False),
    sa.Column("budgets", postgresql.JSONB, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("prefix_hash", sa.Text),
    _label(),
    _recorded_at(),
)

context_pack_item = sa.Table(
    "context_pack_item",
    metadata,
    sa.Column("pack_id", sa.Uuid, primary_key=True),
    sa.Column("ordinal", sa.SmallInteger, primary_key=True),
    sa.Column("section", sa.Text, nullable=False),
    sa.Column("ref", sa.Text, nullable=False),
    sa.Column("node_id", sa.Uuid),
    sa.Column("segment_id", sa.Uuid),
    sa.Column("declassification_id", sa.Uuid),
)

hosted_switch = sa.Table(
    "hosted_switch",
    metadata,
    _id(),
    sa.Column("stopped", sa.Boolean, nullable=False),
    sa.Column("actor", sa.Text, nullable=False),
    sa.Column("reason", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    _recorded_at(),
)

hosted_audit = sa.Table(
    "hosted_audit",
    metadata,
    _id(),
    sa.Column("run_id", sa.Text),
    sa.Column("task", sa.Text, nullable=False),
    sa.Column("template", sa.Text, nullable=False),
    sa.Column("pack_id", sa.Uuid, nullable=False),
    # Read as hosted_audit.c["items"]: hosted_audit.c.items is the column collection's own method.
    sa.Column("items", postgresql.JSONB, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("url", sa.Text, nullable=False),
    sa.Column("model", sa.Text, nullable=False),
    sa.Column("body", sa.Text, nullable=False),
    sa.Column("body_hash", sa.Text, nullable=False),
    sa.Column("reserved_dollars", _DOLLARS, nullable=False),
    sa.Column("ceiling_dollars", _DOLLARS, nullable=False),
    sa.Column("spent_dollars", _DOLLARS, nullable=False, server_default=_DATABASE_FILLS),
    _recorded_at(),
)

model_call = sa.Table(
    "model_call",
    metadata,
    _id(),
    sa.Column("run_id", sa.Text),
    sa.Column("task", sa.Text, nullable=False),
    sa.Column("budget", BUDGET_CLASS, nullable=False),
    sa.Column("engine", ENGINE, nullable=False),
    sa.Column("model", sa.Text, nullable=False),
    sa.Column("weights", sa.Text, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("audit_id", sa.Uuid),
    sa.Column("memo_hit", sa.Boolean, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("streamed", sa.Boolean, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("outcome", _enum(CallOutcome, "call_outcome"), nullable=False),
    sa.Column("finish_reason", sa.Text),
    sa.Column("error", sa.Text),
    sa.Column("prompt_tokens", sa.Integer, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("completion_tokens", sa.Integer, nullable=False, server_default=_DATABASE_FILLS),
    sa.Column("cached_tokens", sa.Integer),
    sa.Column("dollars", _DOLLARS),
    sa.Column("first_token_ms", sa.Integer),
    sa.Column("total_ms", sa.Integer, nullable=False),
    sa.Column("started_at", _TIME, nullable=False),
)

call_memo = sa.Table(
    "call_memo",
    metadata,
    sa.Column("run_id", sa.Text, primary_key=True),
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("response", postgresql.JSONB, nullable=False),
    _label(),
    _recorded_at(),
)
