"""Sources and captures: what was captured is kept once, however often it is captured.

A source is found again by any of three keys, strongest first: its strong ids
(DOI, arXiv, ISBN, a YouTube id...), the vault key of a file captured whole,
and its URL made canonical. A capture whose keys match a source already kept
adds a capture to it, and raises its label if the new capture is more
sensitive; it never changes what the source is.
"""

from __future__ import annotations

import re
import typing
import urllib.parse
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from alfred.core.ids import uuid7
from alfred.store import schema

if typing.TYPE_CHECKING:
    import datetime as dt
    import uuid

    from alfred.core.labels import Label
    from alfred.store.vault import VaultKey
    from alfred.store.vocabulary import CaptureVia, SourceKind

__all__ = ["Captured", "NewCapture", "NewSource", "canonical_uri", "capture"]

# Query parameters that say how a link travelled, never what it points at.
_TRACKING = frozenset({
    "dclid", "fbclid", "gclid", "gbraid", "wbraid", "igshid", "mc_cid", "mc_eid", "msclkid", "yclid", "twclid",
    "_hsenc", "_hsmi", "ref_src", "ref_url", "si", "spm",
})  # fmt: skip
_DEFAULT_PORTS = {"http": 80, "https": 443}
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")


def canonical_uri(uri: str) -> str:
    """Return the form two captures of one web page share: the key that dedups them.

    The scheme becomes https and the host lowercase ASCII (IDNA); credentials,
    a default port, the fragment and tracking parameters go; percent-escapes
    of unreserved characters are decoded and the rest upper-cased (RFC 3986,
    6.2.2). The order of the remaining parameters is kept: some sites read it.
    It is a key, never a link to fetch: the URI as captured is kept beside it.
    """
    parts = urllib.parse.urlsplit(uri.strip())
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise ValueError(f"not a web address: {uri!r}")
    try:
        host = parts.hostname.rstrip(".").encode("idna").decode("ascii")
    except UnicodeError as error:
        raise ValueError(f"not a host name: {parts.hostname!r}") from error
    port = parts.port  # raises ValueError for a port out of range
    netloc = host if port in {None, _DEFAULT_PORTS[scheme]} else f"{host}:{port}"
    query = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING and not key.lower().startswith("utm_")
    ]
    path = _ESCAPE.sub(_normal_escape, parts.path) or "/"
    return urllib.parse.urlunsplit(("https", netloc, path, urllib.parse.urlencode(query), ""))


def _normal_escape(escape: re.Match[str]) -> str:
    character = chr(int(escape[1], 16))
    return character if character in _UNRESERVED else f"%{escape[1].upper()}"


@dataclass(frozen=True)
class NewSource:
    """What a capture says its source is. Its label is the store's to give, from where it came from."""

    kind: SourceKind
    label: Label
    uri: str | None = None
    title: str | None = None
    authors: tuple[str, ...] = ()
    published_at: dt.datetime | None = None
    original_key: VaultKey | None = None
    identifiers: tuple[tuple[str, str], ...] = ()  # (scheme, value): ("doi", "10.1145/3292500.3330701")


@dataclass(frozen=True)
class NewCapture:
    """How it was captured: by which way, on which device, when, and what the user said with it."""

    via: CaptureVia
    device: str
    captured_at: dt.datetime
    instruction: str | None = None


@dataclass(frozen=True)
class Captured:
    """The source a capture is of, the capture, and whether the source is new."""

    source_id: uuid.UUID
    capture_id: uuid.UUID
    new: bool


def capture(connection: sa.Connection, source: NewSource, how: NewCapture) -> Captured:
    """Record a capture, and the source it is of, unless that source is kept already."""
    canonical = canonical_uri(source.uri) if source.uri else None
    found = _find(connection, source, canonical)
    new = found is None
    if found is None:
        try:
            with connection.begin_nested():  # a racing capture may insert it first: then read theirs
                found = _insert(connection, source, canonical)
        except IntegrityError:
            found = _find(connection, source, canonical)
            if found is None:
                raise  # not a race: the source itself is refused
            new = False
    else:
        _raise_label(connection, found, source.label)
    capture_id = uuid7()
    connection.execute(
        sa.insert(schema.capture).values(
            id=capture_id,
            source_id=found,
            via=how.via,
            device=how.device,
            captured_at=how.captured_at,
            instruction=how.instruction,
        )
    )
    return Captured(source_id=found, capture_id=capture_id, new=new)


def _find(connection: sa.Connection, source: NewSource, canonical: str | None) -> uuid.UUID | None:
    """Find the source a capture's keys name, by the strongest key that names one."""
    identifiers, keys = schema.source_identifier, schema.source.c
    if source.identifiers:
        found = connection.execute(
            sa.select(identifiers.c.source_id)
            .where(sa.tuple_(identifiers.c.scheme, identifiers.c.value).in_(source.identifiers))
            .order_by(identifiers.c.source_id)
            .limit(1)
        ).scalar_one_or_none()
        if found is not None:
            return found
    for column, value in ((keys.original_key, source.original_key), (keys.canonical_uri, canonical)):
        if value is not None:
            found = connection.execute(sa.select(keys.id).where(column == value)).scalar_one_or_none()
            if found is not None:
                return found
    return None


def _insert(connection: sa.Connection, source: NewSource, canonical: str | None) -> uuid.UUID:
    source_id = uuid7()
    connection.execute(  # its trigger makes its node
        sa.insert(schema.source).values(
            id=source_id,
            label=source.label,
            kind=source.kind,
            uri=source.uri,
            canonical_uri=canonical,
            title=source.title,
            authors=list(source.authors),
            published_at=source.published_at,
            original_key=source.original_key,
        )
    )
    if source.identifiers:
        connection.execute(
            sa.insert(schema.source_identifier),
            [{"scheme": scheme, "value": value, "source_id": source_id} for scheme, value in source.identifiers],
        )
    return source_id


def _raise_label(connection: sa.Connection, source_id: uuid.UUID, label: Label) -> None:
    """Raise a kept source to a new capture's label, if that is higher: a source's label is its node's."""
    node = schema.node
    floor = sa.literal(label, schema.LABEL)  # typed: psycopg would write a bare enum by its name
    connection.execute(sa.update(node).where(node.c.id == source_id, node.c.label < floor).values(label=floor))
