"""The vault (T0): every original Alfred keeps, named by the BLAKE3 hash of its bytes.

    <root>/ab/cd/abcd...ef    the 64 hex characters of the file's own BLAKE3

A name that is the content's hash gives three properties for free:

* the same bytes are kept once, however often they are captured;
* a file cannot change without its name ceasing to match, which ``verify`` and
  ``check`` notice;
* nothing is ever overwritten by different bytes: the vault only grows.

``put`` is atomic and durable. It streams into a temporary file under
<root>/tmp, on the same filesystem, hashing as it writes; flushes it to disk;
makes it read-only; renames it into place, which is atomic; then flushes the
directory, so that the rename survives a power cut. A reader never sees part of
a file, and a crash leaves at most a temporary file, which ``check`` reports.
Putting bytes the vault already holds re-reads the copy it has: if that copy is
damaged, the new bytes replace it, so a duplicate heals.

Files are readable by their owner only (0400, in 0700 directories): the vault
holds voice notes and documents, the most personal data Alfred has.

The vault is synchronous. Its work is the disk's and BLAKE3's, both of which
release the GIL, so async code calls it through ``asyncio.to_thread`` and
threads may share one Vault.

From a shell, ``python -m alfred.store.vault check [--quick]`` checks the vault
the settings name: every file, re-read and hashed, or with --quick only names
and places. It exits 1 if it finds a problem.
"""

from __future__ import annotations

import argparse
import enum
import os
import re
import sys
import tempfile
import time
import typing
from dataclasses import dataclass
from pathlib import Path

from alfred.core import settings
from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    import io
    from collections.abc import Buffer, Iterable, Iterator, Sequence

__all__ = ["Fault", "NotInVaultError", "Outcome", "Problem", "Report", "Stored", "Vault", "VaultKey", "main"]

_CHUNK = 1 << 20  # 1 MiB: large enough that Python's share of the work vanishes
_KEY = re.compile(r"[0-9a-f]{64}")
_PAIR = re.compile(r"[0-9a-f]{2}")
_FILE_MODE = 0o400
_DIRECTORY_MODE = 0o700
_TEMPORARY = "tmp"


class VaultKey(str):
    """A file's address: the BLAKE3 hash of its bytes, as 64 lowercase hex characters.

    A str, so that it goes into Postgres and f-strings as one; checked when made,
    so that no other str passes for one.
    """

    __slots__ = ()

    def __new__(cls, text: str) -> typing.Self:
        if not _KEY.fullmatch(text):
            raise ValueError(f"a vault key is 64 lowercase hex characters, not {text!r}")
        return super().__new__(cls, text)

    def __repr__(self) -> str:
        return f"VaultKey({str.__repr__(self)})"


class Outcome(enum.StrEnum):
    """What a put did."""

    ADDED = "added"  # the vault did not hold these bytes
    PRESENT = "present"  # it did, intact: nothing was written
    HEALED = "healed"  # it did, damaged: these bytes replaced its copy


@dataclass(frozen=True)
class Stored:
    """Where a put left its bytes, how many there were, and what it did."""

    key: VaultKey
    size: int
    outcome: Outcome


class Fault(enum.StrEnum):
    """What is wrong with a path under the vault's root."""

    DAMAGED = "damaged"  # its bytes no longer hash to its name
    MISPLACED = "misplaced"  # a vault file's name, in another name's directory
    STRAY = "stray"  # nothing a put would have written: another name, a symlink, a wrong depth
    LEFTOVER = "leftover"  # the temporary file of a put that never finished


@dataclass(frozen=True)
class Problem:
    """A path under the root, and what is wrong with it."""

    path: Path
    fault: Fault


@dataclass(frozen=True)
class Report:
    """What ``check`` found: how many files the vault keeps, their bytes, and every problem."""

    files: int
    size: int
    problems: tuple[Problem, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


class _Place(enum.Enum):
    """Where the layout puts an entry that is not at fault."""

    KEPT = enum.auto()  # <root>/ab/cd/abcd...: a file the vault keeps
    TEMPORARY = enum.auto()  # <root>/tmp/...: a put's file, before its rename


class NotInVaultError(LookupError):
    """The vault keeps no file under this key."""

    def __init__(self, key: VaultKey) -> None:
        super().__init__(f"the vault keeps nothing under {key}")
        self.key = key


class Vault:
    """The content-addressed files under one directory."""

    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    @property
    def temporaries(self) -> Path:
        """Where puts write before their rename: never part of the vault, nor of a backup of it."""
        return self._root / _TEMPORARY

    def path(self, key: VaultKey) -> Path:
        """Where the file for ``key`` is, or would be: read it, never write it."""
        return self._root / key[:2] / key[2:4] / key

    def has(self, key: VaultKey) -> bool:
        return self.path(key).is_file()

    def open(self, key: VaultKey) -> io.BufferedReader:
        """Open the file for ``key``, to read."""
        try:
            return self.path(key).open("rb")
        except FileNotFoundError:
            raise NotInVaultError(key) from None

    def put(self, chunks: Iterable[Buffer]) -> Stored:
        """Keep the bytes of ``chunks``, in order, as one file, and say where.

        Each chunk may be any contiguous buffer; one of wider items (an array of
        ints) is kept as its bytes. If ``chunks`` raises, nothing is kept.
        """
        temporaries = self.temporaries
        _make_directories(temporaries)
        descriptor, name = tempfile.mkstemp(prefix="put-", dir=temporaries)
        temporary = Path(name)
        try:
            key, size = _write(descriptor, chunks)
            final = self.path(key)
            if not final.exists():
                outcome = Outcome.ADDED
            elif _hash_of(final) == key:
                return Stored(key, size, Outcome.PRESENT)
            else:
                outcome = Outcome.HEALED
            temporary.chmod(_FILE_MODE)
            _make_directories(final.parent)
            temporary.replace(final)  # atomic: the name now holds the whole file, or the old one
            _sync_directory(final.parent)  # and the rename is on disk
            return Stored(key, size, outcome)
        finally:
            temporary.unlink(missing_ok=True)  # already gone if it was renamed into place

    def put_bytes(self, data: Buffer) -> Stored:
        """Keep ``data``."""
        return self.put((data,))

    def put_file(self, path: Path) -> Stored:
        """Keep a copy of the file at ``path``, read 1 MiB at a time."""
        with path.open("rb") as source:
            return self.put(_chunks_of(source))

    def verify(self, key: VaultKey) -> bool:
        """Whether the file for ``key`` still holds the bytes it was named for."""
        try:
            return _hash_of(self.path(key)) == key
        except FileNotFoundError:
            raise NotInVaultError(key) from None

    def check(self, *, rehash: bool = True, grace: float = 3600.0) -> Report:
        """Walk the vault and report what is wrong in it.

        With ``rehash``, every file is read again and hashed: a scrub, which
        takes as long as reading the whole vault. Without it, only names and
        places are checked. A temporary file is a leftover once it is ``grace``
        seconds old; younger, a put may still be writing it.
        """
        problems: list[Problem] = []
        files = size = 0
        in_progress_since = time.time() - grace
        for path in self._entries():
            place = self._place(path)
            if place is _Place.TEMPORARY:
                if path.lstat().st_mtime < in_progress_since:
                    problems.append(Problem(path, Fault.LEFTOVER))
            elif place is _Place.KEPT:
                files += 1
                size += path.lstat().st_size
                if rehash and _hash_of(path) != path.name:
                    problems.append(Problem(path, Fault.DAMAGED))
            else:
                problems.append(Problem(path, place))
        return Report(files=files, size=size, problems=tuple(sorted(problems, key=lambda p: p.path)))

    def _entries(self) -> Iterator[Path]:
        """Every entry under the root that is not a directory; symlinks are listed, never followed."""
        if not self._root.is_dir():
            return
        for directory, _, names in self._root.walk():
            yield from (directory / name for name in names)

    def _place(self, path: Path) -> _Place | Fault:
        """Say what the layout makes of an entry: a kept file, a put's temporary file, or a fault."""
        if path.is_symlink() or not path.is_file():
            return Fault.STRAY
        match path.relative_to(self._root).parts:
            case (directory, _) if directory == _TEMPORARY:
                return _Place.TEMPORARY
            case (first, second, name) if _PAIR.fullmatch(first) and _PAIR.fullmatch(second) and _KEY.fullmatch(name):
                return _Place.KEPT if name.startswith(first + second) else Fault.MISPLACED
            case _:
                return Fault.STRAY


def _make_directories(directory: Path) -> None:
    """Make a directory and any parents it lacks, flushing each new name into its parent.

    Without the flush, a power cut could lose the name of a new directory, and
    with it every file under it, though each file's bytes reached the disk.
    """
    missing: list[Path] = []
    while not directory.exists():
        missing.append(directory)
        directory = directory.parent
    for level in reversed(missing):  # from the top down: each parent before its children
        try:
            level.mkdir(mode=_DIRECTORY_MODE)
        except FileExistsError:  # another thread made it first: its flush is its own
            continue
        _sync_directory(level.parent)


def _write(descriptor: int, chunks: Iterable[Buffer]) -> tuple[VaultKey, int]:
    """Write ``chunks`` to an open file, hashing them; flush it to disk; return their key and size."""
    hasher = Blake3()
    size = 0
    with os.fdopen(descriptor, "wb") as out:  # closing the file closes the descriptor
        for chunk in chunks:
            piece = memoryview(chunk).cast("B")  # a buffer of wider items, as its bytes
            hasher.update(piece)
            out.write(piece)
            size += piece.nbytes
        out.flush()
        os.fsync(out.fileno())
    return VaultKey(hasher.hexdigest()), size


def _hash_of(path: Path) -> VaultKey:
    """Hash a file's bytes with BLAKE3, reading them straight into one reused buffer."""
    hasher = Blake3()
    buffer = bytearray(_CHUNK)
    view = memoryview(buffer)
    with path.open("rb", buffering=0) as source:
        while count := source.readinto(buffer):
            hasher.update(view[:count])
    return VaultKey(hasher.hexdigest())


def _chunks_of(source: io.BufferedReader) -> Iterator[bytes]:
    while chunk := source.read(_CHUNK):
        yield chunk


def _sync_directory(directory: Path) -> None:
    """Flush a directory's names to disk: fsync on a file covers its bytes, not its name."""
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def main(argv: Sequence[str] | None = None) -> int:
    """Check the vault the settings name; print what was found; return 1 if anything is wrong."""
    parser = argparse.ArgumentParser(
        prog="python -m alfred.store.vault", description="Check the vault: every file whole, and in its place."
    )
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--quick", action="store_true", help="names and places only: do not re-read every file")
    parser.add_argument("--config", type=Path, help="alfred.toml")
    parser.add_argument("--secrets", type=Path, help="the decrypted secrets file")
    arguments = parser.parse_args(argv)
    root = settings.load(file=arguments.config, secrets=arguments.secrets).settings.vault.root
    report = Vault(root).check(rehash=not arguments.quick)
    lines = [f"{root}: {report.files} files, {report.size} bytes, {len(report.problems)} problems"]
    lines += [f"  {problem.fault}: {problem.path}" for problem in report.problems]
    sys.stdout.write("\n".join(lines) + "\n")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
