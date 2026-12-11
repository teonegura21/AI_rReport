"""Segments: an artifact's text, cut into the spans that are retrieved and cited.

Code cuts them and anchors them, never a model (ADR-0009, kept by A005): each
segment is exactly its span of the artifact's text, at code points
[start, end), with the text either side (alfred_native.grounding's
quote_selector: the rule grounding checks quotes by). Re-segmentation never
edits a segment: the old ones expire, and their embeddings go, since a
segment no longer held is no longer searched.
"""

from __future__ import annotations

import typing
import unicodedata
from dataclasses import dataclass

import sqlalchemy as sa

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.store import schema
from alfred_native import Span
from alfred_native.grounding import quote_selector

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence
    from decimal import Decimal

__all__ = ["CONTEXT", "Cut", "add_segments", "replace_segments"]

CONTEXT = 32  # code points of text kept either side of a segment: its quote selector's prefix and suffix


@dataclass(frozen=True)
class Cut:
    """A segment to cut: code points [start, end) of the artifact's text, and where else it is."""

    start: int
    end: int
    media_start: Decimal | None = None  # seconds into the recording
    media_end: Decimal | None = None
    page: int | None = None
    speaker: str | None = None


def add_segments(
    connection: sa.Connection,
    artifact_id: uuid.UUID,
    text: str,
    cuts: Sequence[Cut],
    *,
    label: Label = Label.PUBLIC,
) -> list[uuid.UUID]:
    """Cut an artifact's text into segments, in order, and return their ids.

    ``text`` is the artifact's whole text, in NFC; the cuts must be in order
    and must not overlap. Each segment's label is ``label`` raised to its
    artifact's, by the database.
    """
    if not unicodedata.is_normalized("NFC", text):
        raise ValueError("an artifact's text is kept in NFC: normalize it first")
    previous_end = 0
    rows: list[dict[str, object]] = []
    for ordinal, cut in enumerate(cuts):
        if not previous_end <= cut.start < cut.end <= len(text):
            raise ValueError(f"cut {ordinal} [{cut.start}, {cut.end}) is out of order, empty or past the text")
        if not (_between_characters(text, cut.start) and _between_characters(text, cut.end)):
            raise ValueError(f"cut {ordinal} [{cut.start}, {cut.end}) falls inside a character's combining sequence")
        previous_end = cut.end
        quote = quote_selector(text, Span(cut.start, cut.end), CONTEXT)
        if not unicodedata.is_normalized("NFC", quote.exact):  # the database checks it too: say why first
            raise ValueError(f"cut {ordinal} is not in NFC on its own")
        rows.append(
            {
                "id": uuid7(),
                "artifact_id": artifact_id,
                "ordinal": ordinal,
                "text": quote.exact,
                "position_start": cut.start,
                "position_end": cut.end,
                "quote_prefix": quote.prefix,
                "quote_suffix": quote.suffix,
                "media_start": cut.media_start,
                "media_end": cut.media_end,
                "page": cut.page,
                "speaker": cut.speaker,
                "label": label,
            }
        )
    if rows:
        connection.execute(sa.insert(schema.segment), rows)
    return [typing.cast("uuid.UUID", row["id"]) for row in rows]


_JOINER = "\u200d"  # zero-width joiner: it binds the emoji either side into one


def _between_characters(text: str, index: int) -> bool:
    """Whether a cut at ``index`` leaves every character whole: no mark or joiner is cut from what it follows.

    A combining mark (Unicode's Mn, Mc and Me), a variation selector among
    them, belongs to the character before it, as a joiner does to the emoji
    it joins. NFC cannot tell: a lone accent is in NFC, with nothing to
    compose with.
    """
    if index in {0, len(text)}:
        return True
    following = text[index]
    return following != _JOINER and not unicodedata.category(following).startswith("M")


def replace_segments(
    connection: sa.Connection,
    artifact_id: uuid.UUID,
    text: str,
    cuts: Sequence[Cut],
    *,
    label: Label = Label.PUBLIC,
) -> list[uuid.UUID]:
    """Expire an artifact's segments and cut it again: re-segmentation, never an edit."""
    segment = schema.segment
    expired = (
        connection.execute(
            sa.update(segment)
            .where(segment.c.artifact_id == artifact_id, segment.c.expired_at.is_(None))
            .values(expired_at=sa.func.now())
            .returning(segment.c.id)
        )
        .scalars()
        .all()
    )
    if expired:
        embedding = schema.segment_embedding
        connection.execute(sa.delete(embedding).where(embedding.c.segment_id.in_(expired)))
    return add_segments(connection, artifact_id, text, cuts, label=label)
