"""The templates the gateway renders itself: what a hosted request is made of (docs/plan.md, §11.1, lock 3).

A hosted request carries a template's name and version, and a context pack's
id: never free text. The gateway renders its messages from the template and
from each row of the pack, as the store has the row now
(alfred.store.packs). So all a hosted request can carry is a template's own
text and the text of rows the store calls public.

A template is a TOML file in templates/, named <name>@<version>.toml. Its
``system`` and ``user`` texts name the pack's sections as $placeholders; each
section is rendered as its items, one paragraph each: "[S1] the row's text".
A section the pack does not have is rendered as "(none)"; a section the
template does not name is refused, since a pack meant for another template
would otherwise render quietly wrong.

Templates never change once shipped: each one's BLAKE3 is pinned in
templates/manifest.toml, and a template whose bytes do not match does not
load. The same template and the same rows always render the same bytes,
which is what lets the nightly replay render an audit row again and compare.
"""

from __future__ import annotations

import functools
import importlib.resources
import re
import string
import tomllib
import typing
from dataclasses import dataclass

from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    from alfred.gateway.protocol import Body
    from alfred.store.packs import Pack

__all__ = ["NONE", "Template", "TemplateError", "load", "render"]

NONE = "(none)"
_REF = re.compile(r"(?P<name>[a-z][a-z0-9_.]*)@(?P<version>[0-9]+)")


class TemplateError(Exception):
    """A template that does not exist, does not match its pinned hash, or cannot render the pack."""


@dataclass(frozen=True)
class Template:
    """A prompt the gateway renders: the task it serves, its two texts, and the most an answer may take."""

    ref: str  # name@version
    task: str
    system: str
    user: str
    max_tokens: int

    @property
    def sections(self) -> frozenset[str]:
        """The pack sections the template names."""
        return frozenset(string.Template(self.system).get_identifiers() + string.Template(self.user).get_identifiers())


def load(ref: str) -> Template:
    """Return the template ``ref`` (name@version), checked against its pinned hash."""
    if not _REF.fullmatch(ref):
        raise TemplateError(f"a template is named as name@version, such as research.verdict@1: got {ref!r}")
    folder = importlib.resources.files("alfred.gateway") / "templates"
    file = folder / f"{ref}.toml"
    if not file.is_file():
        raise TemplateError(f"there is no template {ref}")
    data = file.read_bytes()
    hasher = Blake3()
    hasher.update(data)
    if _manifest().get(ref) != hasher.hexdigest():
        raise TemplateError(f"template {ref} is not the one its version names: write a new version, and pin it")
    fields = tomllib.loads(data.decode())
    return Template(
        ref=ref, task=fields["task"], system=fields["system"], user=fields["user"], max_tokens=fields["max_tokens"]
    )


@functools.cache
def _manifest() -> dict[str, str]:
    manifest = importlib.resources.files("alfred.gateway") / "templates" / "manifest.toml"
    return tomllib.loads(manifest.read_text(encoding="utf-8"))["templates"]


def render(template: Template, pack: Pack) -> list[Body]:
    """Return the messages ``template`` makes of ``pack``: a system message, then a user message."""
    unnamed = {item.section for item in pack.items} - template.sections
    if unnamed:
        raise TemplateError(f"template {template.ref} has no place for the sections {sorted(unnamed)}")
    sections: dict[str, str] = {}
    for item in pack.items:
        paragraph = f"[{item.ref}] {item.text}"
        sections[item.section] = f"{sections[item.section]}\n\n{paragraph}" if item.section in sections else paragraph
    filled = {section: sections.get(section, NONE) for section in template.sections}
    return [
        {"role": "system", "content": string.Template(template.system).substitute(filled)},
        {"role": "user", "content": string.Template(template.user).substitute(filled)},
    ]
