"""Settings: one alfred.toml, in layers, each value with its origin (docs/plan.md, §5.5).

Four layers, each overriding the one before it:

1. the defaults, in the dataclasses below;
2. ``alfred.toml``, the machine's configuration;
3. the secrets file: decrypted at start, readable by its owner only, never in git;
4. the environment, as ``ALFRED_<SECTION>__<KEY>``, e.g. ``ALFRED_DATABASE__PORT=5433``.

Every value remembers where it came from (``Loaded.origins``), so "why is the
port 5433?" has an answer: ``Loaded.describe()`` prints each value beside the
file or variable that set it. And four rules keep the layers honest:

* A setting that does not exist is an error, not ignored: a typo must not leave
  a default silently in place. So is an ``ALFRED_`` variable without the ``__``
  between section and key, and a setting given twice in the environment.
* A secret never prints. Its repr is redacted, and so is every error about it.
* A secret may come from the secrets file or the environment, never from
  ``alfred.toml``: a password in the configuration file would sooner or later be
  committed or pasted somewhere.
* A path must be absolute (``~`` is expanded): a relative one would depend on
  the directory Alfred happened to start in.

The layers are read here rather than by pydantic-settings because the origin of
each value is the point of the exercise, and pydantic-settings does not keep it.
"""

from __future__ import annotations

import dataclasses
import os
import re
import stat
import tomllib
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path

if typing.TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = [
    "ENV_PREFIX",
    "BackupSettings",
    "DatabaseSettings",
    "InvalidSettingError",
    "Loaded",
    "Secret",
    "Settings",
    "SettingsError",
    "VaultSettings",
    "load",
]

ENV_PREFIX = "ALFRED_"
_ENV_SEPARATOR = "__"
_DEFAULT = "default"
_MAX_PORT = 65_535
_INTEGER = re.compile(r"-?[0-9]+")  # ASCII only: int() would also take "٥٤٣٢" or " 5432 "


class SettingsError(ValueError):
    """A layer names a setting that does not exist, or gives one a value it cannot take."""


class InvalidSettingError(SettingsError):
    """A section's own check refused one of its values; ``load`` adds where it came from."""

    def __init__(self, key: str, reason: str) -> None:
        super().__init__(f"{key} {reason}")
        self.key = key
        self.reason = reason


@typing.final
class Secret:
    """A string that never prints: its repr and str are redacted.

    Not a dataclass on purpose: ``dataclasses.asdict`` opens nested dataclasses
    and would copy the value out in the clear, whereas a plain object is copied
    whole, redacted repr and all.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str = "") -> None:
        self._value = value

    def reveal(self) -> str:
        """Return the secret itself, for the one place that needs it."""
        return self._value

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        return other.reveal() == self._value

    def __hash__(self) -> int:
        return hash(self._value)

    def __repr__(self) -> str:
        return "Secret('********')" if self._value else "Secret('')"

    __str__ = __repr__


@dataclass(frozen=True)
class DatabaseSettings:
    """Where Postgres is, and how Alfred signs in."""

    host: str = "127.0.0.1"
    port: int = 5432
    name: str = "alfred"
    user: str = "alfred"
    password: Secret = field(default_factory=Secret)

    def __post_init__(self) -> None:
        if not 0 < self.port <= _MAX_PORT:
            raise InvalidSettingError("port", f"must be between 1 and {_MAX_PORT}: got {self.port}")


@dataclass(frozen=True)
class VaultSettings:
    """Where the vault (T0) keeps the originals."""

    root: Path = Path("/var/lib/alfred/vault")

    def __post_init__(self) -> None:
        if not self.root.is_absolute():
            raise InvalidSettingError("root", f"must be an absolute path: got {str(self.root)!r}")


@dataclass(frozen=True)
class BackupSettings:
    """Where restic keeps the backups, and the file that holds the repository's password.

    The repository names a place ("/srv/backup/alfred", "sftp:backup@nas:/alfred",
    "s3:https://..."), never a credential: a backend's keys come from its own
    variables, in the secrets. Empty until the box has somewhere to back up to.
    """

    repository: str = ""
    password_file: Path = Path("/run/alfred/restic-password")

    def __post_init__(self) -> None:
        if not self.password_file.is_absolute():
            raise InvalidSettingError("password_file", f"must be an absolute path: got {str(self.password_file)!r}")


@dataclass(frozen=True)
class Settings:
    """All of Alfred's settings, one section per concern."""

    database: DatabaseSettings = field(default_factory=DatabaseSettings)
    vault: VaultSettings = field(default_factory=VaultSettings)
    backup: BackupSettings = field(default_factory=BackupSettings)


@dataclass(frozen=True)
class Loaded:
    """The settings, and for every ``section.key`` where its value came from."""

    settings: Settings
    origins: Mapping[str, str]

    def describe(self) -> list[str]:
        """Return one line per setting: its value (secrets redacted) and its origin."""
        lines: list[str] = []
        for section in dataclasses.fields(self.settings):
            values = getattr(self.settings, section.name)
            for item in dataclasses.fields(values):
                path = f"{section.name}.{item.name}"
                value: object = getattr(values, item.name)
                shown = str(value) if isinstance(value, Path) else value
                lines.append(f"{path} = {shown!r}  ({self.origins[path]})")
        return lines


@dataclass(frozen=True)
class _Assignment:
    """One layer setting one key: ``[database] port = 5433`` in a file, say."""

    section: str
    key: str
    raw: object
    origin: str  # "file:/etc/alfred/alfred.toml", "env:ALFRED_DATABASE__PORT"
    may_set_secrets: bool
    textual: bool  # the environment's values are all text, parsed to the setting's type

    @property
    def path(self) -> str:
        return f"{self.section}.{self.key}"


def load(
    *,
    file: Path | None = None,
    secrets: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Loaded:
    """Read the layers that are given, in order, and return the settings they make.

    ``environ`` defaults to the process's environment; pass ``{}`` to leave it out.
    """
    assignments: list[_Assignment] = []
    if file is not None:
        assignments.extend(_file_assignments(file, private=False))
    if secrets is not None:
        assignments.extend(_file_assignments(secrets, private=True))
    assignments.extend(_environment_assignments(os.environ if environ is None else environ))

    schema = _schema()
    if unknown := [item for item in assignments if item.key not in schema.get(item.section, {})]:
        listed = ", ".join(f"{item.path} ({item.origin})" for item in unknown)
        raise SettingsError(f"no setting is called {listed}")

    # Any: the values were checked against the schema by _convert, one by one.
    chosen: dict[str, dict[str, typing.Any]] = {section: {} for section in schema}
    origins = {f"{section}.{key}": _DEFAULT for section, keys in schema.items() for key in keys}
    for item in assignments:  # later layers come later, so the last word wins
        chosen[item.section][item.key] = _convert(item, schema[item.section][item.key])
        origins[item.path] = item.origin

    sections: dict[str, typing.Any] = {}
    for section, section_type in typing.get_type_hints(Settings).items():
        try:
            sections[section] = section_type(**chosen[section])
        except InvalidSettingError as invalid:
            path = f"{section}.{invalid.key}"
            raise SettingsError(f"{path}, from {origins[path]}, {invalid.reason}") from None
    return Loaded(settings=Settings(**sections), origins=types.MappingProxyType(origins))


def _schema() -> dict[str, dict[str, typing.Any]]:
    """Return section -> key -> type, read from the dataclasses themselves."""
    return {
        section: typing.get_type_hints(section_type)
        for section, section_type in typing.get_type_hints(Settings).items()
    }


def _file_assignments(path: Path, *, private: bool) -> Iterator[_Assignment]:
    origin = f"{'secrets' if private else 'file'}:{path}"
    try:
        with path.open("rb") as stream:
            # fstat on the open file, not stat on the name: no window to swap the file
            if private and os.fstat(stream.fileno()).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise SettingsError(f"{path} holds secrets, so only its owner may read it (chmod 600)")
            document = tomllib.load(stream)
    except OSError as error:
        raise SettingsError(f"cannot read {path}: {error.strerror}") from error
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"{path} is not valid TOML: {error}") from error
    for section, keys in document.items():
        if not isinstance(keys, dict):
            raise SettingsError(f"{path}: {section} must be a [section] of settings, not a value")
        for key, raw in typing.cast("dict[str, object]", keys).items():
            yield _Assignment(section, key, raw, origin, may_set_secrets=private, textual=False)


def _environment_assignments(environ: Mapping[str, str]) -> list[_Assignment]:
    assignments: dict[str, _Assignment] = {}
    for name, text in sorted(environ.items()):  # sorted: the same error, whatever the order
        if not name.startswith(ENV_PREFIX):
            continue
        section, separator, key = name.removeprefix(ENV_PREFIX).partition(_ENV_SEPARATOR)
        if not (separator and section and key):
            msg = f"{name} is not a setting: they are named {ENV_PREFIX}<SECTION>{_ENV_SEPARATOR}<KEY>"
            raise SettingsError(msg)
        item = _Assignment(section.lower(), key.lower(), text, f"env:{name}", may_set_secrets=True, textual=True)
        if (earlier := assignments.get(item.path)) is not None:
            raise SettingsError(f"{earlier.origin} and {item.origin} both set {item.path}")
        assignments[item.path] = item
    return list(assignments.values())


def _convert(item: _Assignment, kind: object) -> object:
    """Return ``item.raw`` as the type its setting declares, or say why it cannot be."""
    if kind is Secret:
        if not item.may_set_secrets:
            msg = f"{item.path} is a secret: set it in the secrets file or the environment, not in {item.origin}"
            raise SettingsError(msg)
        if isinstance(item.raw, str):
            return Secret(item.raw)
        raise SettingsError(f"{item.path}, from {item.origin}, must be a string")  # and never show it
    raw = item.raw
    if item.textual and kind is int and isinstance(raw, str) and _INTEGER.fullmatch(raw):
        raw = int(raw)
    if kind is int and isinstance(raw, int) and not isinstance(raw, bool):  # TOML's true is not 1
        return raw
    if kind is str and isinstance(raw, str):
        return raw
    if kind is Path and isinstance(raw, str):
        try:
            return Path(raw).expanduser()
        except RuntimeError as error:  # "~someone" with no home directory to expand it to
            raise SettingsError(f"{item.path}, from {item.origin}: {error}") from None
    name = getattr(kind, "__name__", str(kind))
    raise SettingsError(f"{item.path}, from {item.origin}, must be {name}: got {item.raw!r}")
