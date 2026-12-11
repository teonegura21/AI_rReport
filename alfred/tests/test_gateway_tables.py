"""The gateway's tables (m0002): packs, declassifications, the hosted record, calls and the memo.

Most of what keeps private data on the box is the database's: a context
pack's label is the greatest of its items', and a request that leaves the box
must first be admitted to the hosted audit, whose trigger re-reads every label
and refuses with a SQLSTATE of its own (AH001-AH004). These tests show each
rule at work, the races included.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import threading
import typing
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.store import schema
from alfred.store.vocabulary import (
    ArtifactKind,
    BudgetClass,
    CallOutcome,
    Engine,
    FactKind,
    NodeKind,
    PropositionKind,
    SourceKind,
)
from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Callable, Generator, Iterator

pytestmark = pytest.mark.postgres

PUBLIC, PERSONAL, SECRET = Label.PUBLIC, Label.PERSONAL, Label.SECRET
TEXT = "Creatine helps."
EVER = sa.func.tstzrange(dt.datetime(2020, 1, 1, tzinfo=dt.UTC), None)

# The SQLSTATEs the database refuses with.
STOPPED, NOT_PUBLIC, UNCONSENTED, SPENT = "AH001", "AH002", "AH003", "AH004"
CHECK, NOT_NULL = "23514", "23502"


class World:
    """Makes the rows a pack is built from, packs, and requests to the hosted audit."""

    def __init__(self, connection: sa.Connection) -> None:
        self.connection = connection
        self.refs = 0

    def insert(self, table: sa.Table, **values: object) -> uuid.UUID:
        values.setdefault("id", uuid7())
        self.connection.execute(sa.insert(table).values(**values))
        return typing.cast("uuid.UUID", values["id"])

    def label(self, table: sa.Table, id_: uuid.UUID) -> Label:
        return self.connection.execute(sa.select(table.c.label).where(table.c.id == id_)).scalar_one()

    def raise_(self, table: sa.Table, id_: uuid.UUID, label: Label) -> None:
        floor = sa.literal(label, schema.LABEL)  # typed: psycopg would write a bare enum by its name
        self.connection.execute(
            sa.update(table).where(table.c.id == id_).values(label=sa.func.greatest(table.c.label, floor))
        )

    @contextlib.contextmanager
    def refused(self, sqlstate: str) -> Generator[None]:
        """Expect the database to refuse what the block does, with ``sqlstate``, and carry on after it."""
        with pytest.raises(DBAPIError) as caught, self.connection.begin_nested():
            yield
        assert getattr(caught.value.orig, "sqlstate", None) == sqlstate, caught.value

    # ---- what packs are made of ---------------------------------------------------------------

    def source(self, label: Label = PUBLIC) -> uuid.UUID:
        return self.insert(schema.source, label=label, kind=SourceKind.WEB)

    def segment(self, label: Label = PUBLIC, *, source: uuid.UUID | None = None) -> uuid.UUID:
        artifact = self.insert(
            schema.artifact,
            source_id=source or self.source(),
            kind=ArtifactKind.MARKDOWN,
            vault_key=uuid7().hex * 2,
            mime="text/markdown",
            size=len(TEXT),
            produced_by="test@1",
        )
        return self.insert(
            schema.segment,
            artifact_id=artifact,
            ordinal=0,
            text=TEXT,
            position_start=0,
            position_end=len(TEXT),
            label=label,
        )

    def proposition(self, label: Label = PUBLIC) -> uuid.UUID:
        return self.insert(
            schema.proposition, label=label, kind=PropositionKind.CAUSAL, statement="Creatine improves cognition."
        )

    def user_fact(self) -> uuid.UUID:
        return self.insert(
            schema.user_fact,
            label=PERSONAL,
            kind=FactKind.GOAL,
            statement="Sleep eight hours.",
            confidence=0.9,
            valid=EVER,
        )

    def declassification(self, *, sensitive: bool = False, allowed: bool = False) -> uuid.UUID:
        return self.insert(
            schema.declassification,
            input_id=uuid7(),
            input_label=PERSONAL,
            spec="Verify claims P3 and P7 of source S1.",
            model="qwen-fake",
            template="research.declassify@1",
            sensitive=sensitive,
            user_allowed=allowed,
        )

    def pack(self, *rows: tuple[str, uuid.UUID]) -> uuid.UUID:
        """Make a pack of ``rows``, each named by its column: ("segment_id", id), ("node_id", id), ..."""
        pack = self.insert(schema.context_pack, budget=BudgetClass.DEEP)
        for ordinal, (column, row) in enumerate(rows):
            self.item(pack, ordinal, column, row)
        return pack

    def item(self, pack: uuid.UUID, ordinal: int, column: str, row: uuid.UUID) -> None:
        self.refs += 1
        self.connection.execute(
            sa.insert(schema.context_pack_item).values(
                pack_id=pack, ordinal=ordinal, section="evidence", ref=f"S{self.refs}", **{column: row}
            )
        )

    # ---- the record --------------------------------------------------------------------------------

    def audit(self, pack: uuid.UUID, *, reserved: str = "0.10", ceiling: str = "2.00", **extra: object) -> uuid.UUID:
        """Ask the hosted audit to admit a request built from ``pack``; return its row's id."""
        body = json.dumps({"model": "deepseek-fake", "messages": [{"role": "user", "content": "rendered"}]})
        hasher = Blake3()
        hasher.update(body.encode())
        values: dict[str, object] = {
            "task": "research.verdict",
            "template": "research.verdict@1",
            "pack_id": pack,
            "url": "https://hosted.example/v1/chat/completions",
            "model": "deepseek-fake",
            "body": body,
            "body_hash": hasher.hexdigest(),
            "reserved_dollars": Decimal(reserved),
            "ceiling_dollars": Decimal(ceiling),
            **extra,
        }
        return self.insert(schema.hosted_audit, **values)

    def settle(self, audit: uuid.UUID, dollars: str) -> uuid.UUID:
        """Record the call an admitted request made, and what it cost."""
        return self.call(engine=Engine.HOSTED, audit_id=audit, dollars=Decimal(dollars))

    def call(self, **values: object) -> uuid.UUID:
        row: dict[str, object] = {
            "task": "research.verdict",
            "budget": BudgetClass.DEEP,
            "engine": Engine.LOCAL,
            "model": "qwen-fake",
            "outcome": CallOutcome.ANSWERED,
            "total_ms": 120,
            "started_at": dt.datetime.now(dt.UTC),
            **values,
        }
        return self.insert(schema.model_call, **row)

    def switch(self, *, stopped: bool) -> None:
        self.insert(schema.hosted_switch, stopped=stopped, actor="user", reason="a test")


@pytest.fixture
def world(db: sa.Engine) -> Iterator[World]:
    with db.connect() as connection, connection.begin():
        yield World(connection)


def items(world: World, audit: uuid.UUID) -> list[dict[str, str]]:
    query = sa.select(schema.hosted_audit.c["items"]).where(schema.hosted_audit.c.id == audit)  # .c.items: a method
    return world.connection.execute(query).scalar_one()


# ---- a pack's label ------------------------------------------------------------------------------


def test_a_packs_label_is_the_greatest_of_its_items(world: World) -> None:
    public = world.pack(("segment_id", world.segment()), ("node_id", world.proposition()))
    assert world.label(schema.context_pack, public) == PUBLIC
    personal = world.pack(("segment_id", world.segment()), ("node_id", world.user_fact()))
    assert world.label(schema.context_pack, personal) == PERSONAL
    assert world.label(schema.context_pack, world.pack()) == PUBLIC  # nothing in it: nothing to hide


@pytest.mark.parametrize("kind", ["segment", "source", "node", "declassification"])
def test_a_pack_rises_with_any_row_it_names(world: World, kind: str) -> None:
    source = world.source()
    segment = world.segment(source=source)
    proposition = world.proposition()
    spec = world.declassification()
    pack = world.pack(("segment_id", segment), ("node_id", proposition), ("declassification_id", spec))
    other = world.pack(("segment_id", world.segment()))
    raised = {
        "segment": (schema.segment, segment),
        "source": (schema.node, source),  # by cascade: source, artifact, segment, pack
        "node": (schema.node, proposition),
        "declassification": (schema.declassification, spec),
    }[kind]
    world.raise_(*raised, SECRET)
    assert world.label(schema.context_pack, pack) == SECRET
    assert world.label(schema.context_pack, other) == PUBLIC  # and no pack that does not name it


def test_a_pack_never_falls_and_never_changes_but_may_go(world: World) -> None:
    segment = world.segment()
    pack = world.pack(("segment_id", segment))
    world.raise_(schema.context_pack, pack, PERSONAL)  # a rise is allowed
    with world.refused(CHECK):
        world.connection.execute(
            sa.update(schema.context_pack).where(schema.context_pack.c.id == pack).values(label=PUBLIC)
        )
    with world.refused(CHECK):
        world.connection.execute(
            sa.update(schema.context_pack).where(schema.context_pack.c.id == pack).values(budget=BudgetClass.MAX)
        )
    with world.refused(CHECK):
        world.connection.execute(sa.update(schema.context_pack_item).values(section="other"))
    world.connection.execute(sa.delete(schema.context_pack).where(schema.context_pack.c.id == pack))
    assert world.connection.execute(sa.select(sa.func.count()).select_from(schema.context_pack_item)).scalar() == 0


def test_a_deleted_row_leaves_its_packs_and_their_labels(world: World) -> None:
    segment = world.segment(PERSONAL)
    pack = world.pack(("segment_id", segment), ("node_id", world.proposition()))
    world.connection.execute(sa.delete(schema.segment).where(schema.segment.c.id == segment))
    assert world.connection.execute(sa.select(sa.func.count()).select_from(schema.context_pack_item)).scalar() == 1
    assert world.label(schema.context_pack, pack) == PERSONAL  # what it held, it held: labels never fall


def test_an_item_names_exactly_one_row(world: World) -> None:
    pack = world.pack()
    with world.refused(CHECK):
        world.connection.execute(
            sa.insert(schema.context_pack_item).values(
                pack_id=pack, ordinal=0, section="evidence", ref="S1", segment_id=world.segment(),
                node_id=world.proposition(),
            )
        )  # fmt: skip
    with world.refused(CHECK):
        world.connection.execute(
            sa.insert(schema.context_pack_item).values(pack_id=pack, ordinal=0, section="evidence", ref="S1")
        )


# ---- declassifications ---------------------------------------------------------------------------


def test_a_declassification_is_on_the_record_for_good(world: World) -> None:
    spec = world.declassification()
    row = schema.declassification.c.id == spec
    with world.refused(CHECK):
        world.connection.execute(sa.update(schema.declassification).where(row).values(spec="Something else."))
    with world.refused(CHECK):
        world.connection.execute(sa.update(schema.declassification).where(row).values(user_allowed=True))
    with world.refused(CHECK):
        world.connection.execute(sa.delete(schema.declassification).where(row))
    world.raise_(schema.declassification, spec, PERSONAL)  # revoked: raised, never edited
    with world.refused(CHECK):
        world.connection.execute(sa.update(schema.declassification).where(row).values(label=PUBLIC))


def test_only_what_is_not_public_needs_declassifying(world: World) -> None:
    with world.refused(CHECK):
        world.insert(
            schema.declassification,
            input_id=uuid7(),
            input_label=PUBLIC,
            spec="Verify claim P3.",
            model="qwen-fake",
            template="research.declassify@1",
            sensitive=False,
        )


# ---- admission to the hosted audit: what may leave the box ----------------------------------


def test_a_public_pack_is_admitted_with_its_items_as_the_store_has_them(world: World) -> None:
    segment, proposition, spec = world.segment(), world.proposition(), world.declassification()
    pack = world.pack(("segment_id", segment), ("node_id", proposition), ("declassification_id", spec))
    audit = world.audit(pack, items=[{"ref": "S1", "label": "a caller's claim"}])  # overwritten
    assert items(world, audit) == [
        {"ref": "S1", "kind": "segment", "id": str(segment), "label": "public"},
        {"ref": "S2", "kind": "proposition", "id": str(proposition), "label": "public"},
        {"ref": "S3", "kind": "declassification", "id": str(spec), "label": "public"},
    ]


def test_a_pack_that_is_not_public_stays_on_the_box(world: World) -> None:
    with world.refused(NOT_PUBLIC):
        world.audit(world.pack(("segment_id", world.segment(PERSONAL))))
    with world.refused(NOT_PUBLIC):
        world.audit(world.pack(("node_id", world.user_fact())))
    with world.refused(NOT_PUBLIC):
        world.audit(uuid7())  # no such pack


def test_a_row_raised_after_its_pack_was_made_keeps_the_pack_home(world: World) -> None:
    segment = world.segment()
    pack = world.pack(("segment_id", segment))
    world.audit(pack)  # admitted while public
    world.raise_(schema.segment, segment, PERSONAL)
    with world.refused(NOT_PUBLIC):
        world.audit(pack)


def test_a_pack_that_once_held_a_private_row_stays_home(world: World) -> None:
    segment = world.segment(PERSONAL)
    pack = world.pack(("segment_id", segment), ("node_id", world.proposition()))
    world.connection.execute(sa.delete(schema.segment).where(schema.segment.c.id == segment))
    with world.refused(NOT_PUBLIC):
        world.audit(pack)  # every item left is public; the pack, which saw the private one, is not


def test_each_item_is_checked_even_if_the_packs_label_were_wrong(world: World) -> None:
    segment = world.segment()
    pack = world.pack(("segment_id", segment))
    # Raise the segment with every trigger off, so that its pack stays public: a broken rise.
    world.connection.execute(sa.text("SET LOCAL session_replication_role = replica"))
    world.connection.execute(sa.update(schema.segment).where(schema.segment.c.id == segment).values(label=PERSONAL))
    world.connection.execute(sa.text("SET LOCAL session_replication_role = origin"))
    assert world.label(schema.context_pack, pack) == PUBLIC
    with world.refused(NOT_PUBLIC):
        world.audit(pack)


def test_a_sensitive_spec_goes_out_only_with_the_users_yes(world: World) -> None:
    with world.refused(UNCONSENTED):
        world.audit(world.pack(("declassification_id", world.declassification(sensitive=True))))
    world.audit(world.pack(("declassification_id", world.declassification(sensitive=True, allowed=True))))


def test_the_switch_stops_every_hosted_call_and_its_latest_flip_holds(world: World) -> None:
    pack = world.pack(("segment_id", world.segment()))
    world.audit(pack)  # no flip yet: the settings decide
    world.switch(stopped=True)
    with world.refused(STOPPED):
        world.audit(pack)
    world.switch(stopped=False)
    world.audit(pack)
    with world.refused(CHECK):
        world.connection.execute(sa.delete(schema.hosted_switch))  # its history stays


def test_the_ceiling_counts_what_24_hours_cost_or_may_cost(world: World) -> None:
    pack = world.pack(("segment_id", world.segment()))
    first = world.audit(pack, reserved="0.60", ceiling="1.00")
    with world.refused(SPENT):
        world.audit(pack, reserved="0.60", ceiling="1.00")  # 0.60 reserved + 0.60 > 1.00
    world.settle(first, "0.10")  # it cost less than it might have
    second = world.audit(pack, reserved="0.60", ceiling="1.00")  # 0.10 spent + 0.60 fits
    spent = sa.select(schema.hosted_audit.c.spent_dollars).where(schema.hosted_audit.c.id == second)
    assert world.connection.execute(spent).scalar_one() == Decimal("0.10")


def test_the_ceiling_forgets_what_is_older_than_24_hours(world: World) -> None:
    pack = world.pack(("segment_id", world.segment()))
    world.audit(pack, reserved="0.90", ceiling="1.00", recorded_at=sa.func.now() - dt.timedelta(hours=25))
    world.audit(pack, reserved="0.90", ceiling="1.00")


def test_the_record_is_never_changed_nor_deleted(world: World) -> None:
    audit = world.audit(world.pack(("segment_id", world.segment())))
    row = schema.hosted_audit.c.id == audit
    with world.refused(CHECK):
        world.connection.execute(sa.update(schema.hosted_audit).where(row).values(body="{}"))
    with world.refused(CHECK):
        world.connection.execute(sa.delete(schema.hosted_audit).where(row))


def test_the_record_holds_a_request_and_its_hash(world: World) -> None:
    pack = world.pack()
    with world.refused(CHECK):
        world.audit(pack, body="[1, 2]")  # a request is a JSON object
    with world.refused(CHECK):
        world.audit(pack, body_hash="not a hash")
    with world.refused(CHECK):
        world.audit(pack, url="http://hosted.example/v1")  # what leaves, leaves encrypted


# ---- races ----------------------------------------------------------------------------------------


class Elsewhere:
    """Runs work in a transaction of its own, on its own thread, and waits for it to block."""

    def __init__(self, db: sa.Engine, work: Callable[[sa.Connection], object]) -> None:
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, args=(db, work))
        self.thread.start()

    def _run(self, db: sa.Engine, work: Callable[[sa.Connection], object]) -> None:
        try:
            with db.connect() as connection, connection.begin():
                work(connection)
        except BaseException as error:  # noqa: BLE001 - kept for the test thread to see
            self.error = error

    def finish(self) -> BaseException | None:
        self.thread.join(timeout=30)
        assert not self.thread.is_alive(), "it never finished"
        return self.error


def wait_until_blocked(db: sa.Engine, watcher: sa.Connection) -> None:
    """Return once a backend of ``db`` waits on a lock; fail if none does in 10 seconds."""
    query = sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = :db")
    deadline = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=10)
    while dt.datetime.now(dt.UTC) < deadline:
        if watcher.execute(query, {"db": db.url.database}).scalar_one():
            return
    pytest.fail("nothing ever waited")


def committed(db: sa.Engine, make: Callable[[World], uuid.UUID]) -> uuid.UUID:
    with db.connect() as connection, connection.begin():
        return make(World(connection))


def test_two_requests_cannot_both_fit_under_the_ceiling(db: sa.Engine) -> None:
    pack = committed(db, lambda world: world.pack(("segment_id", world.segment())))
    # The watcher polls outside any transaction: pg_stat_activity is read once per transaction.
    with db.connect() as first, db.connect().execution_options(isolation_level="AUTOCOMMIT") as watcher:
        first.begin()
        World(first).audit(pack, reserved="0.60", ceiling="1.00")  # admitted, not yet committed
        second = Elsewhere(db, lambda connection: World(connection).audit(pack, reserved="0.60", ceiling="1.00"))
        wait_until_blocked(db, watcher)  # on the advisory lock, behind the first
        first.commit()
        error = second.finish()
    assert isinstance(error, DBAPIError)
    assert getattr(error.orig, "sqlstate", None) == SPENT


# What rises while an admission is being recorded: a row the pack names (with the rise flowing on to the
# pack, as always, or with every trigger off, so that only that row's own lock can hold it), or the pack.
RISES = {
    "segment": (schema.segment, False),
    "segment-alone": (schema.segment, True),
    "node-alone": (schema.node, True),
    "declassification-alone": (schema.declassification, True),
    "pack": (schema.context_pack, False),
}


@pytest.mark.parametrize("rising", RISES)
def test_no_label_an_admission_read_can_rise_before_the_record_is_committed(db: sa.Engine, rising: str) -> None:
    table, alone = RISES[rising]

    def make(world: World) -> dict[str, uuid.UUID]:
        rows = {"segment": world.segment(), "node": world.proposition(), "declassification": world.declassification()}
        pack = world.pack(
            ("segment_id", rows["segment"]),
            ("node_id", rows["node"]),
            ("declassification_id", rows["declassification"]),
        )
        return {**rows, "context_pack": pack}

    with db.connect() as connection, connection.begin():
        rows = make(World(connection))
    row = rows[table.name]

    def rise(connection: sa.Connection) -> None:
        if alone:
            connection.execute(sa.text("SET LOCAL session_replication_role = replica"))  # no trigger, no cascade
        World(connection).raise_(table, row, PERSONAL)

    with db.connect() as first, db.connect().execution_options(isolation_level="AUTOCOMMIT") as watcher:
        first.begin()
        audit = World(first).audit(rows["context_pack"])  # holds its share locks
        rising_ = Elsewhere(db, rise)
        wait_until_blocked(db, watcher)  # the rise waits for the record...
        first.commit()
        assert rising_.finish() is None  # ...then goes on, with no deadlock
    with db.connect() as connection:
        world = World(connection)
        assert {item["label"] for item in items(world, audit)} == {"public"}  # true when it was admitted
        assert world.label(table, row) == PERSONAL


# ---- the model calls and the memo ---------------------------------------------------------------


def test_a_hosted_call_that_went_out_names_its_record_and_its_cost(world: World) -> None:
    audit = world.audit(world.pack(("segment_id", world.segment())))
    with world.refused(CHECK):
        world.call(engine=Engine.HOSTED)  # out, but not on the record
    with world.refused(CHECK):
        world.call(engine=Engine.HOSTED, audit_id=audit)  # on the record, but not costed
    with world.refused(CHECK):
        world.call(engine=Engine.LOCAL, dollars=Decimal("0.01"))  # the box costs no dollars
    with world.refused(CHECK):
        world.call(engine=Engine.HOSTED, audit_id=audit, dollars=Decimal(0), outcome=CallOutcome.REFUSED, error="no")
    world.settle(audit, "0.02")
    world.call(engine=Engine.HOSTED, outcome=CallOutcome.REFUSED, error="AH002: not public")  # refused: never out
    world.call(engine=Engine.HOSTED, memo_hit=True)  # replayed: never out


def test_a_call_has_an_error_exactly_when_it_was_not_answered(world: World) -> None:
    with world.refused(CHECK):
        world.call(error="but it was answered")
    with world.refused(CHECK):
        world.call(outcome=CallOutcome.FAILED)
    world.call(outcome=CallOutcome.TIMED_OUT, error="no answer in 30 s")


def test_a_replayed_call_costs_nothing(world: World) -> None:
    with world.refused(CHECK):
        world.call(memo_hit=True, prompt_tokens=10)


def test_a_call_is_never_changed_but_may_go(world: World) -> None:
    call = world.call()
    with world.refused(CHECK):
        world.connection.execute(sa.update(schema.model_call).values(total_ms=1))
    world.connection.execute(sa.delete(schema.model_call).where(schema.model_call.c.id == call))


def test_the_memo_holds_one_answer_per_call_of_a_run_and_goes_with_it(world: World) -> None:
    memo = schema.call_memo
    key = "a" * 64
    world.connection.execute(sa.insert(memo).values(run_id="run-1", key=key, response={"choices": []}))
    world.connection.execute(sa.insert(memo).values(run_id="run-2", key=key, response={"choices": []}))
    with world.refused("23505"):
        world.connection.execute(sa.insert(memo).values(run_id="run-1", key=key, response={"choices": []}))
    with world.refused(CHECK):
        world.connection.execute(sa.update(memo).values(response={}))
    assert world.connection.execute(sa.select(memo.c.label).where(memo.c.run_id == "run-1")).scalar_one() == SECRET
    world.connection.execute(sa.delete(memo).where(memo.c.run_id == "run-1"))
    assert world.connection.execute(sa.select(memo.c.run_id)).scalars().all() == ["run-2"]


def test_a_node_of_the_users_is_never_public_so_never_leaves(world: World) -> None:
    user = world.insert(schema.node, kind=NodeKind.USER, label=PERSONAL)
    with world.refused(NOT_PUBLIC):
        world.audit(world.pack(("node_id", user)))
