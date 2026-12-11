"""Labels in the database (m0001, docs/adr/A017): derived rows inherit, labels only rise, rises flow on.

The rules are stated once, as SQL: FLOORS holds a query per rule, each naming
the rows that break it. The unit tests show each rule at work; the property
test builds random worlds, raises random labels, and checks that no query
names a row, ever.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import typing

import pytest
import sqlalchemy as sa
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.exc import DBAPIError

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.store import schema
from alfred.store.vocabulary import (
    ArtifactKind,
    Assigner,
    BudgetClass,
    CaptureVia,
    EntityType,
    FactKind,
    Modality,
    NodeKind,
    Operation,
    PropositionKind,
    RelationType,
    SourceKind,
    Stance,
    ValueType,
    VerdictValue,
)

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Generator, Iterator

pytestmark = pytest.mark.postgres

PUBLIC, PERSONAL, SECRET = Label.PUBLIC, Label.PERSONAL, Label.SECRET
EVER = Range(dt.datetime(2020, 1, 1, tzinfo=dt.UTC), None)
TEXT = "Creatine helps."

# Each query names the rows that break one rule: a label below one its row derives from.
FLOORS = {
    "a facet's label is its node's": """
        SELECT f.id FROM (SELECT id, label FROM source UNION ALL SELECT id, label FROM entity
            UNION ALL SELECT id, label FROM proposition UNION ALL SELECT id, label FROM user_fact
            UNION ALL SELECT id, label FROM decision) AS f
        JOIN node n ON n.id = f.id WHERE f.label <> n.label""",
    "an identifier's label is its source's": """
        SELECT i.value FROM source_identifier i JOIN source s ON s.id = i.source_id WHERE i.label <> s.label""",
    "a capture is personal, and above its source": """
        SELECT c.id FROM capture c JOIN source s ON s.id = c.source_id
        WHERE c.label < s.label OR c.label < 'personal'""",
    "an artifact is above its source": """
        SELECT a.id FROM artifact a JOIN source s ON s.id = a.source_id WHERE a.label < s.label""",
    "a segment is above its artifact": """
        SELECT s.id FROM segment s JOIN artifact a ON a.id = s.artifact_id WHERE s.label < a.label""",
    "an alias is above its entity": """
        SELECT a.alias FROM entity_alias a JOIN entity e ON e.id = a.entity_id WHERE a.label < e.label""",
    "a mention is above its segment and entity": """
        SELECT m.id FROM mention m JOIN segment s ON s.id = m.segment_id LEFT JOIN entity e ON e.id = m.entity_id
        WHERE m.label < s.label OR m.label < e.label""",
    "an assertion is above its proposition, speaker and segment": """
        SELECT a.id FROM assertion a JOIN proposition p ON p.id = a.proposition_id
        JOIN node n ON n.id = a.speaker_id JOIN segment s ON s.id = a.segment_id
        WHERE a.label < p.label OR a.label < n.label OR a.label < s.label""",
    "a verdict is above its proposition and evidence": """
        SELECT v.id FROM verdict v JOIN proposition p ON p.id = v.proposition_id
        WHERE v.label < p.label OR v.label < ANY (
            SELECT a.label FROM verdict_evidence e JOIN assertion a ON a.id = e.assertion_id
            WHERE e.verdict_id = v.id)""",
    "an attribute is above its subject, value and evidence": """
        SELECT t.id FROM attribute t JOIN node s ON s.id = t.subject_id LEFT JOIN node v ON v.id = t.value_node_id
        WHERE t.label < s.label OR t.label < v.label OR t.label < ANY (
            SELECT a.label FROM attribute_evidence e JOIN assertion a ON a.id = e.assertion_id
            WHERE e.attribute_id = t.id)""",
    "a relation is above its ends and evidence": """
        SELECT r.id FROM relation r JOIN node s ON s.id = r.src_id JOIN node d ON d.id = r.dst_id
        WHERE r.label < s.label OR r.label < d.label OR r.label < ANY (
            SELECT g.label FROM relation_evidence e JOIN segment g ON g.id = e.segment_id
            WHERE e.relation_id = r.id)""",
    "a user fact is personal, and above its evidence": """
        SELECT f.id FROM user_fact f WHERE f.label < 'personal' OR f.label < ANY (
            SELECT a.label FROM user_fact_evidence e JOIN assertion a ON a.id = e.assertion_id
            WHERE e.user_fact_id = f.id)""",
    "a context pack is above every row it names (m0002)": """
        SELECT p.id FROM context_pack p JOIN context_pack_item i ON i.pack_id = p.id
        LEFT JOIN node n ON n.id = i.node_id LEFT JOIN segment s ON s.id = i.segment_id
        LEFT JOIN declassification d ON d.id = i.declassification_id
        WHERE p.label < coalesce(n.label, s.label, d.label)""",
    "an embedding's label is its parent's": """
        SELECT e.segment_id FROM segment_embedding e JOIN segment s ON s.id = e.segment_id WHERE e.label <> s.label
        UNION ALL SELECT e.proposition_id FROM proposition_embedding e JOIN proposition p ON p.id = e.proposition_id
            WHERE e.label <> p.label
        UNION ALL SELECT e.entity_id FROM entity_embedding e JOIN entity n ON n.id = e.entity_id
            WHERE e.label <> n.label""",
}


def broken_rules(connection: sa.Connection) -> list[str]:
    return [rule for rule, query in FLOORS.items() if connection.execute(sa.text(query)).first() is not None]


class Rows:
    """Makes rows of every kind, with what a test cares about given and the rest made up."""

    def __init__(self, connection: sa.Connection) -> None:
        self.connection = connection
        self.user = self.insert(schema.node, kind=NodeKind.USER, label=PERSONAL)
        self.model = connection.execute(
            sa.insert(schema.embedding_model)
            .values(name="test-embedding", revision="r1", dims=3)
            .returning(schema.embedding_model.c.id)
        ).scalar_one()

    def insert(self, table: sa.Table, **values: object) -> uuid.UUID:
        if "id" in table.c:
            values.setdefault("id", uuid7())
        self.connection.execute(sa.insert(table).values(**values))
        return typing.cast("uuid.UUID", values.get("id"))

    def label(self, table: sa.Table, id_: uuid.UUID) -> Label:
        return self.connection.execute(sa.select(table.c.label).where(table.c.id == id_)).scalar_one()

    def raise_(self, table: sa.Table, id_: uuid.UUID, label: Label) -> None:
        """Raise a row's label to at least ``label``: a facet's, on its node."""
        if "node_kind" in table.c:
            table = schema.node
        # Typed: bare inside greatest(), a Python enum would reach psycopg, which writes enums by name.
        floor = sa.literal(label, schema.LABEL)
        self.connection.execute(
            sa.update(table).where(table.c.id == id_).values(label=sa.func.greatest(table.c.label, floor))
        )

    @contextlib.contextmanager
    def refused(self, match: str) -> Generator[None]:
        """Expect the database to refuse what the block does, and carry on after it."""
        with pytest.raises(DBAPIError, match=match), self.connection.begin_nested():
            yield

    # ---- one maker per kind of row, each with its parents' ids --------------------------

    def source(self, label: Label = PUBLIC) -> uuid.UUID:
        source = self.insert(schema.source, label=label, kind=SourceKind.WEB)
        self.insert(schema.source_identifier, scheme="doi", value=f"10.0/{source}", source_id=source)
        self.insert(schema.capture, source_id=source, via=CaptureVia.PWA, device="iPhone", captured_at=EVER.lower)
        return source

    def artifact(self, source: uuid.UUID, label: Label = PUBLIC) -> uuid.UUID:
        return self.insert(
            schema.artifact,
            source_id=source,
            kind=ArtifactKind.MARKDOWN,
            vault_key=uuid7().hex * 2,
            mime="text/markdown",
            size=len(TEXT),
            produced_by="test@1",
            label=label,
        )

    def segment(self, artifact: uuid.UUID, label: Label = PUBLIC) -> uuid.UUID:
        segment = self.insert(
            schema.segment,
            artifact_id=artifact,
            ordinal=self.connection.execute(sa.select(sa.func.count()).select_from(schema.segment)).scalar_one(),
            text=TEXT,
            position_start=0,
            position_end=len(TEXT),
            label=label,
        )
        self.insert(schema.segment_embedding, segment_id=segment, model_id=self.model, vec=[1.0, 0.0, 0.0])
        return segment

    def entity(self, label: Label = PUBLIC, alias_label: Label = PUBLIC) -> uuid.UUID:
        entity = self.insert(schema.entity, label=label, type=EntityType.CONCEPT, name="Creatine")
        self.insert(schema.entity_alias, entity_id=entity, alias="creatine", folded="creatine", label=alias_label)
        self.insert(schema.entity_embedding, entity_id=entity, model_id=self.model, vec=[0.0, 1.0, 0.0])
        return entity

    def mention(self, segment: uuid.UUID, entity: uuid.UUID | None, label: Label = PUBLIC) -> uuid.UUID:
        return self.insert(
            schema.mention,
            segment_id=segment,
            surface="Creatine",
            span_start=0,
            span_end=8,
            entity_id=entity,
            assigned_by=Assigner.EXACT if entity else None,
            label=label,
        )

    def proposition(self, label: Label = PUBLIC) -> uuid.UUID:
        proposition = self.insert(
            schema.proposition, label=label, kind=PropositionKind.CAUSAL, statement="Creatine improves cognition."
        )
        self.insert(schema.proposition_embedding, proposition_id=proposition, model_id=self.model, vec=[0.0, 0.0, 1.0])
        return proposition

    def assertion(
        self, proposition: uuid.UUID, speaker: uuid.UUID, segment: uuid.UUID, label: Label = PUBLIC
    ) -> uuid.UUID:
        return self.insert(
            schema.assertion,
            proposition_id=proposition,
            speaker_id=speaker,
            segment_id=segment,
            quote_exact="Creatine helps",
            quote_start=0,
            quote_end=14,
            stance=Stance.ASSERTS,
            modality=Modality.ASSERTED,
            label=label,
        )

    def verdict(self, proposition: uuid.UUID, evidence: list[uuid.UUID]) -> uuid.UUID:
        verdict = self.insert(
            schema.verdict, proposition_id=proposition, value=VerdictValue.CONTESTED, rationale="Mixed trials."
        )
        for cited in evidence:
            self.insert(schema.verdict_evidence, verdict_id=verdict, assertion_id=cited)
        return verdict

    def predicate(self, name: str = "test.note", *, functional: bool = False) -> str:
        if self.connection.execute(sa.select(schema.predicate).where(schema.predicate.c.name == name)).first():
            return name
        self.connection.execute(
            sa.insert(schema.predicate).values(
                name=name, value_type=ValueType.TEXT, functional=functional, description="A predicate for tests."
            )
        )
        return name

    def attribute(
        self, subject: uuid.UUID, evidence: list[uuid.UUID], value_node: uuid.UUID | None = None
    ) -> uuid.UUID:
        if value_node is not None:
            name = "test.link"
            if not self.connection.execute(sa.select(schema.predicate).where(schema.predicate.c.name == name)).first():
                self.connection.execute(
                    sa.insert(schema.predicate).values(
                        name=name, value_type=ValueType.NODE, functional=False, description="A link for tests."
                    )
                )
            values: dict[str, object] = {"predicate": name, "value_node_id": value_node}
        else:
            values = {"predicate": self.predicate(), "value_text": "a value"}
        attribute = self.insert(schema.attribute, subject_id=subject, valid=EVER, **values)
        for cited in evidence:
            self.insert(schema.attribute_evidence, attribute_id=attribute, assertion_id=cited)
        return attribute

    def relation(self, src: uuid.UUID, dst: uuid.UUID, evidence: list[uuid.UUID]) -> uuid.UUID:
        relation = self.insert(schema.relation, src_id=src, dst_id=dst, type=RelationType.ABOUT, created_by="test")
        for segment in evidence:
            self.insert(schema.relation_evidence, relation_id=relation, segment_id=segment)
        return relation

    def user_fact(self, evidence: list[uuid.UUID], label: Label = PERSONAL) -> uuid.UUID:
        fact = self.insert(
            schema.user_fact,
            label=label,
            kind=FactKind.GOAL,
            statement="Sleep eight hours.",
            confidence=0.9,
            valid=EVER,
        )
        for cited in evidence:
            self.insert(schema.user_fact_evidence, user_fact_id=fact, assertion_id=cited)
        return fact

    def pack(self, rows: list[tuple[str, uuid.UUID]]) -> uuid.UUID:
        """Make a context pack of ``rows``, each named by its column: ("segment_id", id) or ("node_id", id)."""
        pack = self.insert(schema.context_pack, budget=BudgetClass.NORMAL)
        for ordinal, (column, row) in enumerate(rows):
            self.connection.execute(
                sa.insert(schema.context_pack_item).values(
                    pack_id=pack, ordinal=ordinal, section="evidence", ref=f"S{ordinal + 1}", **{column: row}
                )
            )
        return pack


@pytest.fixture
def rows(db: sa.Engine) -> Iterator[Rows]:
    with db.connect() as connection, connection.begin():
        yield Rows(connection)


# ---- inheritance ---------------------------------------------------------------------------


def test_a_derived_row_takes_its_parents_label_whatever_it_is_given(rows: Rows) -> None:
    artifact = rows.artifact(rows.source(PERSONAL), label=PUBLIC)
    segment = rows.segment(artifact, label=PUBLIC)
    assert (rows.label(schema.artifact, artifact), rows.label(schema.segment, segment)) == (PERSONAL, PERSONAL)
    assert broken_rules(rows.connection) == []


def test_a_row_may_be_more_sensitive_than_its_parents(rows: Rows) -> None:
    artifact = rows.artifact(rows.source(PUBLIC), label=SECRET)
    assert rows.label(schema.artifact, artifact) is SECRET
    assert rows.label(schema.segment, rows.segment(artifact)) is SECRET


def test_an_alias_from_a_private_note_stays_personal_on_a_public_entity(rows: Rows) -> None:
    entity = rows.entity(PUBLIC, alias_label=PERSONAL)
    alias = rows.connection.execute(
        sa.select(schema.entity_alias.c.label).where(schema.entity_alias.c.entity_id == entity)
    ).scalar_one()
    assert (rows.label(schema.entity, entity), alias) == (PUBLIC, PERSONAL)


# ---- labels only rise, and rises flow on -------------------------------------------------


def test_a_label_never_falls(rows: Rows) -> None:
    source = rows.source(PERSONAL)
    artifact = rows.artifact(source)
    with rows.refused("may rise, never fall: personal to public"):
        rows.connection.execute(sa.update(schema.node).where(schema.node.c.id == source).values(label=PUBLIC))
    with rows.refused("may rise, never fall"):
        rows.connection.execute(sa.update(schema.artifact).where(schema.artifact.c.id == artifact).values(label=PUBLIC))


def test_raising_a_source_raises_everything_made_from_it_and_nothing_else(rows: Rows) -> None:
    source = rows.source(PUBLIC)
    segment = rows.segment(rows.artifact(source))
    entity, proposition = rows.entity(), rows.proposition()
    mention = rows.mention(segment, entity)
    assertion = rows.assertion(proposition, entity, segment)
    verdict = rows.verdict(proposition, [assertion])
    attribute = rows.attribute(entity, [assertion])
    relation = rows.relation(entity, proposition, [segment])
    fact = rows.user_fact([assertion])

    rows.raise_(schema.source, source, SECRET)

    raised = {
        "source": rows.label(schema.source, source),
        "segment": rows.label(schema.segment, segment),
        "mention": rows.label(schema.mention, mention),
        "assertion": rows.label(schema.assertion, assertion),
        "verdict": rows.label(schema.verdict, verdict),
        "attribute": rows.label(schema.attribute, attribute),
        "relation": rows.label(schema.relation, relation),
        "user fact": rows.label(schema.user_fact, fact),
    }
    assert raised == dict.fromkeys(raised, SECRET)
    assert (rows.label(schema.entity, entity), rows.label(schema.proposition, proposition)) == (PUBLIC, PUBLIC)
    assert broken_rules(rows.connection) == []


def test_new_evidence_raises_what_it_supports(rows: Rows) -> None:
    public_segment = rows.segment(rows.artifact(rows.source(PUBLIC)))
    personal_segment = rows.segment(rows.artifact(rows.source(PERSONAL)))
    entity, proposition = rows.entity(), rows.proposition()
    personal = rows.assertion(proposition, entity, personal_segment)
    secret = rows.assertion(proposition, entity, public_segment, label=SECRET)

    assert rows.label(schema.verdict, rows.verdict(proposition, [personal])) is PERSONAL
    assert rows.label(schema.attribute, rows.attribute(entity, [personal])) is PERSONAL
    assert rows.label(schema.relation, rows.relation(entity, proposition, [personal_segment])) is PERSONAL
    assert rows.label(schema.user_fact, rows.user_fact([secret])) is SECRET
    assert broken_rules(rows.connection) == []


def test_a_speaker_or_a_value_more_sensitive_than_the_fact_raises_it(rows: Rows) -> None:
    segment = rows.segment(rows.artifact(rows.source(PUBLIC)))
    proposition = rows.proposition()
    by_the_user = rows.assertion(proposition, rows.user, segment)
    assert rows.label(schema.assertion, by_the_user) is PERSONAL
    personal_entity = rows.entity(PERSONAL)
    assert rows.label(schema.attribute, rows.attribute(rows.entity(), [], value_node=personal_entity)) is PERSONAL


# ---- what is never public, and what never changes ------------------------------------------


def test_the_user_and_their_facts_decisions_captures_and_corrections_are_never_public(rows: Rows) -> None:
    with rows.refused("node_personal_kinds"):
        rows.insert(schema.node, kind=NodeKind.USER, label=PUBLIC)
    with rows.refused("user_fact_is_personal|node_personal_kinds"):
        rows.user_fact([], label=PUBLIC)
    with rows.refused("decision_is_personal|node_personal_kinds"):
        rows.insert(schema.decision, label=PUBLIC, title="Buy the box")
    source = rows.source(PUBLIC)
    with rows.refused("capture_is_personal"):
        rows.insert(
            schema.capture,
            source_id=source,
            via=CaptureVia.SHORTCUT,
            device="iPhone",
            captured_at=EVER.lower,
            label=PUBLIC,
        )
    with rows.refused("ops_log_is_personal"):
        rows.insert(
            schema.ops_log, op=Operation.CONFIRM, target_hash="0" * 64, target_quote={}, actor="user", label=PUBLIC
        )


def test_a_facets_label_is_changed_on_its_node(rows: Rows) -> None:
    source = rows.source(PUBLIC)
    with rows.refused("the label of a source is its node's: update node"):
        rows.connection.execute(sa.update(schema.source).where(schema.source.c.id == source).values(label=SECRET))


def test_verdicts_their_evidence_and_the_ops_log_are_append_only(rows: Rows) -> None:
    segment = rows.segment(rows.artifact(rows.source(PUBLIC)))
    proposition = rows.proposition()
    assertion = rows.assertion(proposition, rows.entity(), segment)
    verdict = rows.verdict(proposition, [assertion])
    rows.insert(schema.ops_log, op=Operation.CONFIRM, target_hash="0" * 64, target_quote={}, actor="user")
    for statement in (
        sa.update(schema.verdict).values(rationale="Rewritten."),
        sa.delete(schema.verdict),
        sa.text("TRUNCATE verdict CASCADE"),
        sa.delete(schema.verdict_evidence),
        sa.update(schema.ops_log).values(actor="someone else"),
        sa.delete(schema.ops_log),
        sa.text("TRUNCATE ops_log"),
    ):
        with rows.refused("is append-only"):
            rows.connection.execute(statement)
    rows.raise_(schema.proposition, proposition, PERSONAL)  # a cascade still reaches a verdict's labels
    assert rows.label(schema.verdict, verdict) is PERSONAL


def test_the_checks_stand_behind_the_triggers(rows: Rows) -> None:
    artifact = rows.artifact(rows.source(PERSONAL))
    rows.connection.execute(sa.text("SET LOCAL session_replication_role = replica"))  # no triggers, no keys
    with rows.refused("segment_label_floor"):
        rows.insert(
            schema.segment,
            artifact_id=artifact,
            artifact_label=PERSONAL,
            ordinal=99,
            text=TEXT,
            position_start=0,
            position_end=len(TEXT),
            label=PUBLIC,
        )


# ---- the schema's other rules --------------------------------------------------------------


def test_a_functional_predicate_has_one_value_at_a_time(rows: Rows) -> None:
    employer = rows.predicate("user.employer", functional=True)

    def employed(name: str, start: int, end: int | None) -> uuid.UUID:
        valid = Range(dt.datetime(start, 1, 1, tzinfo=dt.UTC), dt.datetime(end, 1, 1, tzinfo=dt.UTC) if end else None)
        return rows.insert(schema.attribute, subject_id=rows.user, predicate=employer, value_text=name, valid=valid)

    acme = employed("Acme", 2021, 2024)
    with rows.refused("attribute_one_value_at_a_time"):
        employed("Beta", 2023, None)
    employed("Beta", 2024, None)  # the range is half-open: [2021, 2024) and [2024, ...) do not meet
    rows.connection.execute(  # the past was wrong: expire the row, and write what was true
        sa.update(schema.attribute).where(schema.attribute.c.id == acme).values(expired_at=sa.func.now())
    )
    employed("Acme", 2021, 2023)
    rows.predicate("user.hobby")
    rows.insert(schema.attribute, subject_id=rows.user, predicate="user.hobby", value_text="chess", valid=EVER)
    rows.insert(schema.attribute, subject_id=rows.user, predicate="user.hobby", value_text="go", valid=EVER)


def test_an_attribute_holds_one_value_of_its_predicates_type(rows: Rows) -> None:
    with rows.refused("attribute_one_value_of_its_type"):
        rows.insert(schema.attribute, subject_id=rows.user, predicate=rows.predicate(), value_number=3.0, valid=EVER)


def test_an_embedding_has_its_models_dimensions(rows: Rows) -> None:
    segment = rows.segment(rows.artifact(rows.source()))
    rows.connection.execute(sa.delete(schema.segment_embedding))
    with rows.refused("segment_embedding_dims"):
        rows.insert(schema.segment_embedding, segment_id=segment, model_id=rows.model, vec=[1.0, 0.0, 0.0, 0.0])


def test_a_segment_is_exactly_its_span_and_in_nfc(rows: Rows) -> None:
    artifact = rows.artifact(rows.source())
    with rows.refused("segment_position_is_the_text"):
        rows.insert(schema.segment, artifact_id=artifact, ordinal=7, text=TEXT, position_start=0, position_end=3)
    decomposed = "Cre\u0301atine"  # e and a combining acute: NFC composes them
    with rows.refused("segment_text_check"):
        rows.insert(
            schema.segment,
            artifact_id=artifact,
            ordinal=8,
            text=decomposed,
            position_start=0,
            position_end=len(decomposed),
        )


# ---- the property ----------------------------------------------------------------------------

LABELS = st.sampled_from(list(Label))
INDEX = st.integers(0, 7)  # taken modulo the number of candidates


@st.composite
def worlds(draw: st.DrawFn) -> dict[str, typing.Any]:
    """Draw a random world: every kind of row, with random labels, under random parents."""
    return {
        "sources": draw(st.lists(LABELS, min_size=1, max_size=3)),
        "artifacts": draw(st.lists(st.tuples(INDEX, LABELS), min_size=1, max_size=3)),
        "segments": draw(st.lists(st.tuples(INDEX, LABELS), min_size=1, max_size=4)),
        "entities": draw(st.lists(st.tuples(LABELS, LABELS), min_size=1, max_size=3)),
        "propositions": draw(st.lists(LABELS, min_size=1, max_size=2)),
        "mentions": draw(st.lists(st.tuples(INDEX, st.none() | INDEX, LABELS), max_size=3)),
        "assertions": draw(st.lists(st.tuples(INDEX, st.none() | INDEX, INDEX, LABELS), min_size=1, max_size=4)),
        "verdicts": draw(st.lists(st.tuples(INDEX, st.lists(INDEX, max_size=3)), max_size=2)),
        "attributes": draw(st.lists(st.tuples(INDEX, st.none() | INDEX, st.lists(INDEX, max_size=2)), max_size=2)),
        "relations": draw(st.lists(st.tuples(INDEX, INDEX, st.lists(INDEX, max_size=2)), max_size=2)),
        "facts": draw(
            st.lists(st.tuples(st.sampled_from([PERSONAL, SECRET]), st.lists(INDEX, max_size=2)), max_size=2)
        ),
        "packs": draw(
            st.lists(st.lists(st.tuples(st.sampled_from(["segment", "node"]), INDEX), max_size=3), max_size=2)
        ),
    }


RAISES = st.lists(
    st.tuples(st.sampled_from(["node", "artifact", "segment", "mention", "assertion"]), INDEX, LABELS), max_size=6
)


def build(rows: Rows, world: dict[str, typing.Any]) -> dict[str, list[uuid.UUID]]:
    def pick(ids: list[uuid.UUID], index: int) -> uuid.UUID:
        return ids[index % len(ids)]

    def picks(ids: list[uuid.UUID], indexes: list[int]) -> list[uuid.UUID]:
        return sorted({pick(ids, index) for index in indexes}) if ids else []

    made: dict[str, list[uuid.UUID]] = {}
    made["source"] = [rows.source(label) for label in world["sources"]]
    made["artifact"] = [rows.artifact(pick(made["source"], i), label) for i, label in world["artifacts"]]
    made["segment"] = [rows.segment(pick(made["artifact"], i), label) for i, label in world["segments"]]
    made["entity"] = [rows.entity(label, alias) for label, alias in world["entities"]]
    made["proposition"] = [rows.proposition(label) for label in world["propositions"]]
    made["mention"] = [
        rows.mention(pick(made["segment"], s), None if e is None else pick(made["entity"], e), label)
        for s, e, label in world["mentions"]
    ]
    made["assertion"] = [
        rows.assertion(
            pick(made["proposition"], p),
            rows.user if speaker is None else pick(made["entity"], speaker),
            pick(made["segment"], s),
            label,
        )
        for p, speaker, s, label in world["assertions"]
    ]
    nodes = [rows.user, *made["source"], *made["entity"], *made["proposition"]]
    for p, cited in world["verdicts"]:
        rows.verdict(pick(made["proposition"], p), picks(made["assertion"], cited))
    for subject, value, cited in world["attributes"]:
        value_node = None if value is None else pick(nodes, value)
        rows.attribute(pick(nodes, subject), picks(made["assertion"], cited), value_node=value_node)
    related: set[tuple[uuid.UUID, uuid.UUID]] = set()  # one current relation of a type between two nodes
    for src, dst, cited in world["relations"]:
        ends = (pick(nodes, src), pick(nodes, dst))
        if ends[0] != ends[1] and ends not in related:
            related.add(ends)
            rows.relation(*ends, picks(made["segment"], cited))
    made["fact"] = [rows.user_fact(picks(made["assertion"], cited), label) for label, cited in world["facts"]]
    made["node"] = [*nodes, *made["fact"]]
    made["pack"] = [
        rows.pack([(f"{kind}_id", pick(made[kind], index)) for kind, index in items]) for items in world["packs"]
    ]
    return made


# Every example runs in a transaction rolled back after it, so the one database is safe to share.
@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(world=worlds(), raises=RAISES)
def test_no_label_is_ever_below_one_its_row_derives_from(
    db: sa.Engine, world: dict[str, typing.Any], raises: list[tuple[str, int, Label]]
) -> None:
    with db.connect() as connection, connection.begin() as transaction:  # rolled back: one database serves all
        rows = Rows(connection)
        made = build(rows, world)
        assert broken_rules(connection) == []
        tables = {"node": schema.node, "artifact": schema.artifact, "segment": schema.segment}
        tables |= {"mention": schema.mention, "assertion": schema.assertion}
        for kind, index, label in raises:
            if made[kind]:
                rows.raise_(tables[kind], made[kind][index % len(made[kind])], label)
                assert broken_rules(connection) == [], f"after raising a {kind} to {label.value}"
        transaction.rollback()
