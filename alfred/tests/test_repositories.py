"""The repositories (alfred.store): sources and captures, artifacts, segments, embeddings, search, attributes."""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import threading
import time
import typing
from decimal import Decimal

import psycopg
import psycopg.sql
import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.dialects.postgresql import Range

from alfred.core.labels import Label
from alfred.store import attributes, embeddings, schema, search, segments, sources
from alfred.store.artifacts import add_artifact
from alfred.store.embeddings import Embedded
from alfred.store.nodes import the_user
from alfred.store.vault import Outcome, Stored, VaultKey
from alfred.store.vocabulary import ArtifactKind, CaptureVia, SourceKind, ValueType

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Iterator, Mapping

PUBLIC, PERSONAL, SECRET = Label.PUBLIC, Label.PERSONAL, Label.SECRET
NOW = dt.datetime(2026, 12, 11, 9, 30, tzinfo=dt.UTC)
SHARED = sources.NewCapture(via=CaptureVia.SHORTCUT, device="iPhone", captured_at=NOW)


def year(value: int) -> dt.datetime:
    return dt.datetime(value, 1, 1, tzinfo=dt.UTC)


def web(uri: str, label: Label = PUBLIC, *, identifiers: tuple[tuple[str, str], ...] = ()) -> sources.NewSource:
    return sources.NewSource(kind=SourceKind.WEB, label=label, uri=uri, identifiers=identifiers)


def stored(key_character: str = "a", size: int = 10) -> Stored:
    return Stored(key=VaultKey(key_character * 64), size=size, outcome=Outcome.ADDED)


@pytest.fixture
def connection(db: sa.Engine) -> Iterator[sa.Connection]:
    with db.connect() as connection, connection.begin():
        yield connection


def label_of(connection: sa.Connection, table: sa.Table, id_: uuid.UUID) -> Label:
    return connection.execute(sa.select(table.c.label).where(table.c.id == id_)).scalar_one()


# ---- canonical URIs (no database) ------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "canonical"),
    [
        ("HTTP://Example.COM/a", "https://example.com/a"),
        ("https://example.com", "https://example.com/"),
        ("https://example.com:443/a", "https://example.com/a"),
        ("https://example.com:8443/a", "https://example.com:8443/a"),
        ("https://user:hunter2@example.com/a", "https://example.com/a"),
        ("https://example.com/a#section-2", "https://example.com/a"),
        ("https://example.com/a?utm_source=x&b=2&fbclid=y&a=1", "https://example.com/a?b=2&a=1"),
        ("https://example.com/%7euser/%2f%41", "https://example.com/~user/%2FA"),
        ("https://example.com./a", "https://example.com/a"),
        ("https://bücher.example/a", "https://xn--bcher-kva.example/a"),
        ("  https://example.com/a  ", "https://example.com/a"),
    ],
)
def test_one_page_has_one_canonical_uri(given: str, canonical: str) -> None:
    assert sources.canonical_uri(given) == canonical


@pytest.mark.parametrize("given", ["ftp://example.com/a", "mailto:someone@example.com", "example.com/a", "https://"])
def test_only_a_web_address_has_one(given: str) -> None:
    with pytest.raises(ValueError, match="not a web address"):
        sources.canonical_uri(given)


# ---- nodes and captures ------------------------------------------------------------------------


@pytest.mark.postgres
def test_the_user_is_made_once(connection: sa.Connection) -> None:
    user = the_user(connection)
    assert the_user(connection) == user
    assert label_of(connection, schema.node, user) is PERSONAL


@pytest.mark.postgres
def test_a_page_captured_twice_is_kept_once(connection: sa.Connection) -> None:
    first = sources.capture(connection, web("https://example.com/talk"), SHARED)
    again = sources.capture(connection, web("http://EXAMPLE.com/talk?utm_campaign=x#t=60"), SHARED)
    assert (first.new, again.new) == (True, False)
    assert again.source_id == first.source_id
    assert again.capture_id != first.capture_id
    captures = connection.execute(sa.select(sa.func.count()).select_from(schema.capture)).scalar_one()
    assert captures == 2


@pytest.mark.postgres
def test_a_strong_id_or_a_file_finds_a_source_whatever_its_url(connection: sa.Connection) -> None:
    paper = sources.capture(
        connection, web("https://arxiv.org/abs/2401.00001", identifiers=(("doi", "10.1/x"),)), SHARED
    )
    by_doi = sources.capture(connection, web("https://doi.org/10.1/x", identifiers=(("doi", "10.1/x"),)), SHARED)
    pdf = sources.NewSource(kind=SourceKind.PDF, label=PUBLIC, original_key=VaultKey("b" * 64))
    first_pdf = sources.capture(connection, pdf, SHARED)
    same_pdf = sources.capture(connection, pdf, SHARED)
    assert by_doi.source_id == paper.source_id
    assert (same_pdf.source_id, same_pdf.new) == (first_pdf.source_id, False)


@pytest.mark.postgres
def test_a_more_sensitive_capture_raises_the_source(connection: sa.Connection) -> None:
    public = sources.capture(connection, web("https://example.com/a"), SHARED)
    sources.capture(connection, web("https://example.com/a", label=PERSONAL), SHARED)
    sources.capture(connection, web("https://example.com/a", label=PUBLIC), SHARED)  # never lowers it
    assert label_of(connection, schema.source, public.source_id) is PERSONAL


@pytest.mark.postgres
def test_two_captures_racing_for_one_page_keep_it_once(db: sa.Engine) -> None:
    racer: list[sources.Captured] = []
    # The watcher polls outside any transaction: pg_stat_activity is read once per transaction, and a
    # watcher that kept one open would read its first, stale snapshot for ever.
    with db.connect() as first, db.connect().execution_options(isolation_level="AUTOCOMMIT") as watcher:
        first.begin()
        winner = sources.capture(first, web("https://example.com/race"), SHARED)  # held, uncommitted

        def second_capture() -> None:
            with db.connect() as second, second.begin():
                racer.append(sources.capture(second, web("https://example.com/race"), SHARED))

        thread = threading.Thread(target=second_capture)
        thread.start()
        for _ in range(500):  # wait until the second capture is blocked on the first's row: the race is on
            waiting = watcher.execute(
                sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = :db"),
                {"db": db.url.database},
            ).scalar_one()
            if waiting:
                break
            time.sleep(0.01)
        else:
            pytest.fail("the second capture never waited for the first")
        first.commit()
        thread.join(timeout=30)
    assert len(racer) == 1
    assert (racer[0].source_id, racer[0].new) == (winner.source_id, False)
    with db.connect() as connection:
        sources_kept = connection.execute(sa.select(sa.func.count()).select_from(schema.source)).scalar_one()
        nodes_kept = connection.execute(sa.select(sa.func.count()).select_from(schema.node)).scalar_one()
    assert (sources_kept, nodes_kept) == (1, 1), "the loser's node went with its savepoint"


# ---- artifacts and segments --------------------------------------------------------------------


@pytest.mark.postgres
def test_an_artifact_is_recorded_once_and_only_raised(connection: sa.Connection) -> None:
    source = sources.capture(connection, web("https://example.com/a"), SHARED).source_id
    first = add_artifact(
        connection,
        source_id=source,
        kind=ArtifactKind.MARKDOWN,
        stored=stored(),
        mime="text/markdown",
        produced_by="t@1",
    )
    again = add_artifact(
        connection,
        source_id=source,
        kind=ArtifactKind.MARKDOWN,
        stored=stored(),
        mime="text/markdown",
        produced_by="t@1",
        label=SECRET,
    )
    assert again == first
    assert label_of(connection, schema.artifact, first) is SECRET


def an_artifact(connection: sa.Connection, label: Label = PUBLIC, key: str = "a") -> uuid.UUID:
    source = sources.capture(connection, web(f"https://example.com/{key}", label=label), SHARED).source_id
    return add_artifact(
        connection,
        source_id=source,
        kind=ArtifactKind.TRANSCRIPT,
        stored=stored(key),
        mime="text/plain",
        produced_by="t@1",
    )


TALK = "Les élèves étudient. Café 🙂 au lait. A third sentence."
FIRST = "Les élèves étudient."
SECOND = "Café 🙂 au lait."  # 15 code points: the emoji is one
FIRST_CUT = segments.Cut(TALK.index(FIRST), TALK.index(FIRST) + len(FIRST))
SECOND_CUT = segments.Cut(TALK.index(SECOND), TALK.index(SECOND) + len(SECOND))


@pytest.mark.postgres
def test_segments_are_their_spans_anchored_by_quote_and_time(connection: sa.Connection) -> None:
    artifact = an_artifact(connection)
    cuts = [
        dataclasses.replace(FIRST_CUT, media_start=Decimal("0.000"), media_end=Decimal("2.500"), speaker="A"),
        dataclasses.replace(SECOND_CUT, media_start=Decimal("2.500"), media_end=Decimal("4.000"), speaker="B"),
    ]
    ids = segments.add_segments(connection, artifact, TALK, cuts)
    rows = connection.execute(
        sa.select(schema.segment).where(schema.segment.c.id.in_(ids)).order_by(schema.segment.c.ordinal)
    ).all()
    assert [row.text for row in rows] == [FIRST, SECOND]
    second = SECOND_CUT
    assert (rows[1].quote_prefix, rows[1].quote_suffix) == (TALK[: second.start], TALK[second.end :])
    assert [(row.ordinal, row.media_start, row.speaker) for row in rows] == [
        (0, Decimal(0), "A"),
        (1, Decimal("2.5"), "B"),
    ]


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("text", "cuts", "message"),
    [
        ("Cafe\u0301", [segments.Cut(0, 5)], "kept in NFC"),
        (TALK, [FIRST_CUT, segments.Cut(10, 30)], "out of order"),
        (TALK, [segments.Cut(5, 5)], "empty"),
        (TALK, [segments.Cut(0, len(TALK) + 1)], "past the text"),
        ("\u0229\u0301x", [segments.Cut(1, 3)], "inside a character's combining sequence"),  # e-cedilla, acute
        ("Hi \U0001f469\u200d\U0001f4bb!", [segments.Cut(0, 4)], "inside a character's combining sequence"),
    ],
)
def test_a_cut_must_be_of_the_text_in_order(
    connection: sa.Connection, text: str, cuts: list[segments.Cut], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        segments.add_segments(connection, an_artifact(connection), text, cuts)


@pytest.mark.postgres
def test_cutting_again_expires_the_old_segments_and_their_vectors(connection: sa.Connection) -> None:
    artifact = an_artifact(connection)
    model = embeddings.register(connection, name="test", revision="r1", dims=3)
    old = segments.add_segments(connection, artifact, TALK, [FIRST_CUT])
    embeddings.put(connection, model, Embedded.SEGMENT, {old[0]: [1.0, 0.0, 0.0]})
    new = segments.replace_segments(connection, artifact, TALK, [FIRST_CUT, SECOND_CUT])
    segment = schema.segment
    current = connection.execute(sa.select(segment.c.id).where(segment.c.expired_at.is_(None))).scalars().all()
    assert sorted(current) == sorted(new)
    vectors = connection.execute(sa.select(sa.func.count()).select_from(schema.segment_embedding)).scalar_one()
    assert vectors == 0


# ---- embeddings and search -------------------------------------------------------------------


@pytest.fixture
def library(connection: sa.Connection) -> dict[str, uuid.UUID]:
    """Return three segments, one per label, each with a vector and words of its own."""
    made: dict[str, uuid.UUID] = {}
    model = embeddings.register(connection, name="test", revision="r1", dims=3)
    for key, label, text, vector in [
        ("a", PUBLIC, "Creatine improves short-term memory.", [1.0, 0.0, 0.0]),
        ("b", PERSONAL, "My notes on creatine and sleep.", [0.9, 0.1, 0.0]),
        ("c", SECRET, "Creatine dose from my doctor.", [0.8, 0.2, 0.0]),
    ]:
        artifact = an_artifact(connection, label, key)
        (made[label.value],) = segments.add_segments(connection, artifact, text, [segments.Cut(0, len(text))])
        embeddings.put(connection, model, Embedded.SEGMENT, {made[label.value]: vector})
    return made


@pytest.mark.postgres
def test_a_model_is_registered_once(connection: sa.Connection) -> None:
    first = embeddings.register(connection, name="Qwen/Qwen3-Embedding-4B", revision="abc", dims=2560)
    assert embeddings.register(connection, name="Qwen/Qwen3-Embedding-4B", revision="abc", dims=2560) == first
    other = embeddings.register(connection, name="Qwen/Qwen3-Embedding-4B", revision="abc", dims=1024)
    assert other.id != first.id  # truncated (Matryoshka): another model


@pytest.mark.postgres
def test_a_vector_must_have_its_models_dimensions(connection: sa.Connection, library: dict[str, uuid.UUID]) -> None:
    model = embeddings.register(connection, name="test", revision="r1", dims=3)
    with pytest.raises(ValueError, match="makes vectors of 3, not 2"):
        embeddings.put(connection, model, Embedded.SEGMENT, {library["public"]: [1.0, 0.0]})
    with pytest.raises(ValueError, match="makes vectors of 3, not 4"):
        search.nearest(connection, model, Embedded.SEGMENT, [1.0, 0.0, 0.0, 0.0], ceiling=PUBLIC)


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("ceiling", "found"),
    [(PUBLIC, ["public"]), (PERSONAL, ["public", "personal"]), (SECRET, ["public", "personal", "secret"])],
)
def test_search_returns_nothing_above_its_ceiling(
    connection: sa.Connection, library: dict[str, uuid.UUID], ceiling: Label, found: list[str]
) -> None:
    model = embeddings.register(connection, name="test", revision="r1", dims=3)
    nearest = search.nearest(connection, model, Embedded.SEGMENT, [1.0, 0.0, 0.0], ceiling=ceiling)
    assert [hit.id for hit in nearest] == [library[label] for label in found], "nearest first"
    by_text = search.text_search(connection, "creatine", ceiling=ceiling)
    assert sorted(hit.id for hit in by_text) == sorted(library[label] for label in found)


@pytest.mark.postgres
def test_an_index_a_failed_build_left_invalid_is_built_again(db: sa.Engine) -> None:
    with db.begin() as connection:
        model = embeddings.register(connection, name="test", revision="r1", dims=3)
    embeddings.index(db, model)
    name = model.index_name(Embedded.SEGMENT)
    flag = "UPDATE pg_index SET indisvalid = {} WHERE indexrelid = to_regclass(:n)"
    with db.begin() as connection:  # what a CREATE INDEX CONCURRENTLY that failed leaves behind
        connection.execute(sa.text(flag.format("false")), {"n": name})
    embeddings.index(db, model)
    with db.connect() as connection:
        valid = connection.execute(
            sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:n)"), {"n": name}
        ).scalar_one()
    assert valid is True


@pytest.mark.postgres
def test_text_search_finds_only_current_segments(connection: sa.Connection) -> None:
    artifact = an_artifact(connection)
    (old,) = segments.add_segments(connection, artifact, TALK, [FIRST_CUT])
    (new,) = segments.replace_segments(connection, artifact, TALK, [FIRST_CUT])
    assert [hit.id for hit in search.text_search(connection, "élèves", ceiling=SECRET)] == [new]
    assert old != new


@pytest.mark.postgres
def test_text_search_reads_queries_as_the_web_does(connection: sa.Connection, library: dict[str, uuid.UUID]) -> None:
    assert [hit.id for hit in search.text_search(connection, '"short-term memory"', ceiling=SECRET)] == [
        library["public"]
    ]
    assert [hit.id for hit in search.text_search(connection, "creatine -doctor -notes", ceiling=SECRET)] == [
        library["public"]
    ]
    assert search.text_search(connection, "zebra", ceiling=SECRET) == []


@pytest.mark.postgres
def test_each_model_gets_valid_indexes_that_search_uses(db: sa.Engine) -> None:
    with db.begin() as connection:
        model = embeddings.register(connection, name="test", revision="r1", dims=3)
    embeddings.index(db, model)
    embeddings.index(db, model)  # again: nothing to do
    with db.connect() as connection, connection.begin():
        names = [model.index_name(embedded) for embedded in Embedded]
        valid = connection.execute(
            sa.text(
                "SELECT relname, indisvalid FROM pg_index JOIN pg_class c ON c.oid = indexrelid WHERE relname = ANY(:n)"
            ),
            {"n": names},
        ).all()
        assert sorted(valid) == sorted((name, True) for name in names)

        sent: list[tuple[str, Mapping[str, object]]] = []

        def keep(
            _conn: object, _cursor: object, statement: str, parameters: object, _context: object, _many: object
        ) -> None:
            sent.append((statement, typing.cast("Mapping[str, object]", parameters)))  # what psycopg is given

        event.listen(connection, "before_cursor_execute", keep)
        search.nearest(connection, model, Embedded.SEGMENT, [1.0, 0.0, 0.0], ceiling=PUBLIC)
        event.remove(connection, "before_cursor_execute", keep)
        connection.execute(sa.text("SET LOCAL enable_seqscan = off"))  # an empty table: make the index the plan
        plan = generic_plan(connection, *sent[-1])
    assert f"Index Scan using {model.index_name(Embedded.SEGMENT)}" in plan, plan


def generic_plan(connection: sa.Connection, statement: str, parameters: Mapping[str, object]) -> str:
    """Return the plan a statement gets as a prepared statement's generic plan, for any values of its parameters.

    psycopg prepares a statement on the server after its fifth run, and
    Postgres may then plan it once for every value: such a plan can use a
    partial index only if the statement itself names the index's model. A
    plain EXPLAIN cannot show this: it plans with the values substituted.
    """
    order: list[str] = []

    def numbered(placeholder: re.Match[str]) -> str:
        if placeholder[1] not in order:
            order.append(placeholder[1])
        return f"${order.index(placeholder[1]) + 1}"

    prepared = re.sub(r"%\((\w+)\)s", numbered, statement)
    raw = connection.connection.driver_connection
    assert isinstance(raw, psycopg.Connection)
    driver = typing.cast("psycopg.Connection[tuple[object, ...]]", raw)  # psycopg's rows: tuples, by default
    values = ", ".join(psycopg.sql.Literal(parameters[name]).as_string(driver) for name in order)
    driver.execute(f"PREPARE nearest_plan AS {prepared}".encode())
    driver.execute(b"SET LOCAL plan_cache_mode = force_generic_plan")
    lines = driver.execute(f"EXPLAIN EXECUTE nearest_plan({values})".encode()).fetchall()
    return "\n".join(str(line[0]) for line in lines)


# ---- attributes --------------------------------------------------------------------------------


def a_predicate(connection: sa.Connection, name: str, *, functional: bool) -> str:
    connection.execute(
        sa.insert(schema.predicate).values(
            name=name, value_type=ValueType.TEXT, functional=functional, description="For tests."
        )
    )
    return name


@pytest.mark.postgres
def test_a_new_value_cuts_the_old_one_back_and_history_is_kept(db: sa.Engine) -> None:
    # System time is a transaction's (now()): each statement of the user model is its own transaction
    # here, so that each is a belief of its own moment.
    with db.begin() as connection:
        user = the_user(connection)
        employer = a_predicate(connection, "user.employer", functional=True)
        attributes.state(connection, subject_id=user, predicate=employer, value="Acme", valid=Range(year(2020), None))
    with db.begin() as connection:
        believed = connection.execute(sa.select(sa.func.now())).scalar_one()
    with db.begin() as connection:
        attributes.state(
            connection, subject_id=user, predicate=employer, value="Beta", valid=Range(year(2023), year(2025))
        )

    def held(rows: typing.Iterable[typing.Any]) -> list[tuple[str, int, int | None]]:
        return sorted((row.value_text, row.valid.lower.year, row.valid.upper and row.valid.upper.year) for row in rows)

    with db.connect() as connection:

        def at(when: int, believed_at: dt.datetime | None = None) -> list[str]:
            found = attributes.values(
                connection, subject_id=user, predicate=employer, at=year(when), believed_at=believed_at
            )
            return [str(h.value) for h in found]

        assert (at(2021), at(2024), at(2026)) == (["Acme"], ["Beta"], ["Acme"])
        assert at(2024, believed_at=believed) == ["Acme"], "as Alfred held it before Beta was stated"
        attribute = schema.attribute
        current = connection.execute(sa.select(attribute).where(attribute.c.expired_at.is_(None))).all()
        expired = connection.execute(sa.select(attribute).where(attribute.c.expired_at.is_not(None))).all()
    assert held(current) == [("Acme", 2020, 2023), ("Acme", 2025, None), ("Beta", 2023, 2025)]
    assert held(expired) == [("Acme", 2020, None)], "what was believed before is kept, expired"


@pytest.mark.postgres
def test_a_piece_written_back_keeps_its_evidence_and_label(connection: sa.Connection) -> None:
    user = the_user(connection)
    employer = a_predicate(connection, "user.employer", functional=True)
    segment = segments.add_segments(connection, an_artifact(connection, PERSONAL), TALK, [FIRST_CUT])[0]
    proposition = connection.execute(
        sa.insert(schema.proposition)
        .values(id=user.__class__(int=1 << 76), label=PUBLIC, kind="factual", statement="I work at Acme.")
        .returning(schema.proposition.c.id)
    ).scalar_one()
    said = connection.execute(
        sa.insert(schema.assertion)
        .values(
            id=user.__class__(int=(1 << 76) + 1),
            proposition_id=proposition,
            speaker_id=user,
            segment_id=segment,
            quote_exact="Les élèves",
            quote_start=0,
            quote_end=10,
            stance="asserts",
            modality="asserted",
        )
        .returning(schema.assertion.c.id)
    ).scalar_one()
    attributes.state(
        connection, subject_id=user, predicate=employer, value="Acme", valid=Range(year(2020), None), evidence=[said]
    )
    attributes.state(connection, subject_id=user, predicate=employer, value="Beta", valid=Range(year(2023), None))
    piece = connection.execute(
        sa.select(schema.attribute).where(
            schema.attribute.c.value_text == "Acme", schema.attribute.c.expired_at.is_(None)
        )
    ).one()
    cited = (
        connection.execute(
            sa.select(schema.attribute_evidence.c.assertion_id).where(
                schema.attribute_evidence.c.attribute_id == piece.id
            )
        )
        .scalars()
        .all()
    )
    assert (cited, piece.label) == ([said], PERSONAL)


@pytest.mark.postgres
def test_a_piece_written_back_keeps_a_label_raised_above_its_floors(connection: sa.Connection) -> None:
    user = the_user(connection)
    employer = a_predicate(connection, "user.employer", functional=True)
    acme = attributes.state(
        connection, subject_id=user, predicate=employer, value="Acme", valid=Range(year(2020), None)
    )
    attribute = schema.attribute
    connection.execute(sa.update(attribute).where(attribute.c.id == acme).values(label=SECRET))  # the user said so
    attributes.state(connection, subject_id=user, predicate=employer, value="Beta", valid=Range(year(2023), None))
    piece = connection.execute(
        sa.select(attribute.c.label).where(attribute.c.value_text == "Acme", attribute.c.expired_at.is_(None))
    ).scalar_one()
    assert piece is SECRET


@pytest.mark.postgres
def test_a_predicate_that_is_not_functional_holds_many_values(connection: sa.Connection) -> None:
    user = the_user(connection)
    hobby = a_predicate(connection, "user.hobby", functional=False)
    for name in ("chess", "go"):
        attributes.state(connection, subject_id=user, predicate=hobby, value=name, valid=Range(year(2020), None))
    held = attributes.values(connection, subject_id=user, predicate=hobby, at=year(2021))
    assert sorted(str(h.value) for h in held) == ["chess", "go"]


@pytest.mark.postgres
def test_a_value_must_be_of_its_predicates_type_and_time(connection: sa.Connection) -> None:
    user = the_user(connection)
    note = a_predicate(connection, "user.note", functional=False)
    with pytest.raises(TypeError, match="takes a text value, not float"):
        attributes.state(connection, subject_id=user, predicate=note, value=3.0, valid=Range(year(2020), None))
    connection.execute(
        sa.insert(schema.predicate).values(
            name="user.height", value_type=ValueType.NUMBER, functional=True, description="For tests."
        )
    )
    with pytest.raises(TypeError, match="takes a number value, not bool"):  # bool is an int to Python, not here
        attributes.state(
            connection, subject_id=user, predicate="user.height", value=True, valid=Range(year(2020), None)
        )
    with pytest.raises(LookupError, match="no predicate is called"):
        attributes.state(
            connection, subject_id=user, predicate="user.nothing", value="x", valid=Range(year(2020), None)
        )
    with pytest.raises(ValueError, match="valid is empty"):
        attributes.state(connection, subject_id=user, predicate=note, value="x", valid=Range(year(2020), year(2020)))
