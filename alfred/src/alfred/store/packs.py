"""Context packs (m0002; docs/plan.md, §5.5): what a request is built from, row by row.

``make_pack`` names rows of the store, in the order they are rendered, each
under the reference an answer cites it by. ``read_pack`` reads them back with
the label and the text each row has now: a pack holds no text of its own, so
a renderer can only render what the store holds, under the label the store
gives it at that moment.
"""

from __future__ import annotations

import typing
from dataclasses import dataclass

import sqlalchemy as sa

from alfred.core.ids import uuid7
from alfred.store import schema

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Mapping, Sequence

    from alfred.core.labels import Label
    from alfred.store.vocabulary import BudgetClass

__all__ = ["Item", "NewItem", "Pack", "make_pack", "read_pack"]

type RowKind = typing.Literal["node", "segment", "declassification"]


@dataclass(frozen=True)
class NewItem:
    """A row to put in a pack: which section, under which reference, and the row itself."""

    section: str
    ref: str  # S1, P7: what an answer cites it by
    kind: RowKind  # which table the row is in: a node (of any kind), a segment, a declassified spec
    row_id: uuid.UUID


@dataclass(frozen=True)
class Item:
    """A pack's row, as the store has it now."""

    section: str
    ref: str
    kind: str  # the node's kind (source, entity, proposition, user_fact, ...), segment, or declassification
    row_id: uuid.UUID
    label: Label
    text: str


@dataclass(frozen=True)
class Pack:
    """A pack, with its items in the order they are rendered."""

    id: uuid.UUID
    budget: BudgetClass
    label: Label
    items: tuple[Item, ...]


def make_pack(
    connection: sa.Connection,
    budget: BudgetClass,
    items: Sequence[NewItem],
    *,
    budgets: Mapping[str, int] | None = None,
) -> uuid.UUID:
    """Make a pack of ``items``, in order, and return its id. Its label is the store's to work out."""
    pack = uuid7()
    connection.execute(sa.insert(schema.context_pack).values(id=pack, budget=budget, budgets=dict(budgets or {})))
    for ordinal, item in enumerate(items):
        connection.execute(
            sa.insert(schema.context_pack_item).values(
                pack_id=pack, ordinal=ordinal, section=item.section, ref=item.ref, **{f"{item.kind}_id": item.row_id}
            )
        )
    return pack


def read_pack(connection: sa.Connection, pack_id: uuid.UUID) -> Pack | None:
    """Return a pack with each item's label and text as the store has them now, or None if there is no such pack."""
    pack = schema.context_pack
    head = connection.execute(sa.select(pack.c.budget, pack.c.label).where(pack.c.id == pack_id)).one_or_none()
    if head is None:
        return None
    return Pack(id=pack_id, budget=head.budget, label=head.label, items=tuple(_items(connection, pack_id)))


def _items(connection: sa.Connection, pack_id: uuid.UUID) -> list[Item]:
    item = schema.context_pack_item
    node, segment, spec = schema.node, schema.segment, schema.declassification
    proposition, entity, source = schema.proposition, schema.entity, schema.source
    fact, decision = schema.user_fact, schema.decision
    kind = sa.case(
        (item.c.node_id.is_not(None), sa.cast(node.c.kind, sa.Text)),
        (item.c.segment_id.is_not(None), sa.literal("segment")),
        else_=sa.literal("declassification"),
    )
    # Each kind's text: what a renderer shows of it. One of these is not null for each item.
    text = sa.func.coalesce(
        segment.c.text,
        spec.c.spec,
        proposition.c.statement,
        entity.c.name + sa.func.coalesce(": " + entity.c.description, ""),
        sa.func.coalesce(source.c.title, source.c.canonical_uri, source.c.uri, ""),
        fact.c.statement,
        decision.c.title,
        sa.case((node.c.kind == "user", sa.literal("the user"))),
    )
    query = (
        sa.select(
            item.c.section,
            item.c.ref,
            kind.label("kind"),
            sa.func.coalesce(item.c.node_id, item.c.segment_id, item.c.declassification_id).label("row_id"),
            sa.func.coalesce(node.c.label, segment.c.label, spec.c.label).label("label"),
            text.label("text"),
        )
        .select_from(item)
        .outerjoin(node, node.c.id == item.c.node_id)
        .outerjoin(segment, segment.c.id == item.c.segment_id)
        .outerjoin(spec, spec.c.id == item.c.declassification_id)
        .outerjoin(proposition, proposition.c.id == item.c.node_id)
        .outerjoin(entity, entity.c.id == item.c.node_id)
        .outerjoin(source, source.c.id == item.c.node_id)
        .outerjoin(fact, fact.c.id == item.c.node_id)
        .outerjoin(decision, decision.c.id == item.c.node_id)
        .where(item.c.pack_id == pack_id)
        .order_by(item.c.ordinal)
    )
    return [
        Item(section=row.section, ref=row.ref, kind=row.kind, row_id=row.row_id, label=row.label, text=row.text or "")
        for row in connection.execute(query)
    ]
