"""Sensitivity labels: what an item may reach, computed from its provenance.

Every row Alfred stores carries one of three labels (docs/plan.md, §11.1):

* ``public``: captured from a public URL, paper or book;
* ``personal``: notes, voice notes, chats, the user model, decisions and
  trajectories;
* ``secret``: credentials, health and finance. It never leaves the box, never
  enters the sandbox, and is redacted from traces.

They are ordered public < personal < secret, and what is derived from items
carries the highest of their labels: an entity described from one public and
one personal source is personal (``derived``). Only a public item may leave
the box, and then only as the gateway renders it (§11.1, lock 3).

A label comes from provenance, never from a caller's say-so. So an item
derived from nothing is an error, not public: a privacy rule fails closed.
"""

from __future__ import annotations

import enum

__all__ = ["Label", "derived", "may_leave_the_box"]


class Label(enum.Enum):
    """How sensitive an item is. The values are those the store keeps."""

    PUBLIC = "public"
    PERSONAL = "personal"
    SECRET = "secret"  # noqa: S105 - the name of a label, not a password

    @property
    def rank(self) -> int:
        """Its place in public < personal < secret, from 0."""
        return _RANKS[self]


_RANKS: dict[Label, int] = {Label.PUBLIC: 0, Label.PERSONAL: 1, Label.SECRET: 2}


def derived(first: Label, *rest: Label) -> Label:
    """Return the label of what is derived from items with these labels: the highest.

    At least one is required: what is derived from nothing has no provenance,
    and a label without provenance would fail open.
    """
    return max((first, *rest), key=lambda label: label.rank)


def may_leave_the_box(label: Label) -> bool:
    """Whether an item with this label may be sent off the box at all."""
    return label is Label.PUBLIC
