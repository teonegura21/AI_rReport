"""Backups of Postgres and the vault, kept by restic, and the drill that proves they restore.

A run is two restic snapshots, tagged with the run's id:

1. the database: pg_dump's custom format, consistent as of one moment,
   streamed into ``restic backup --stdin``;
2. the vault, taken after the dump. The vault only grows, so every file the
   dump names is in it; a file put meanwhile is merely not yet named.

restic encrypts and deduplicates both, so a nightly run stores only what is
new. Point-in-time recovery (a base backup and the WAL) is A20's: until then,
a restore is as of the last run.

The drill restores the newest run into a scratch database and a scratch
directory, and checks what it got: the schema at its newest revision; the
vault whole (every file hashes to its name); and every artifact's file there,
so that database and vault agree. It reports how long the restore took, which
A20 holds under an hour.

Run as ``python -m alfred.store.backup {init,run,drill}``: alfred-backup.timer
runs it nightly, alfred-restore-drill.timer monthly (deploy/systemd). The
drill makes a database and creates the vector extension in it, so it signs
in as a superuser; the nightly run needs only to read.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import typing
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa

from alfred.core import settings as settings_module
from alfred.core.ids import uuid7
from alfred.store import database, migrate, schema
from alfred.store.vault import Report, Vault, VaultKey

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence

    from alfred.core.settings import BackupSettings, DatabaseSettings, Settings

__all__ = ["BackupError", "Drill", "Restic", "Run", "back_up", "drill", "latest_run", "main"]

DUMP_NAME = "alfred.pgdump"  # the name the dump has inside its snapshot
_TAG = "alfred"
_PARTIAL = 3  # restic backup's exit status when it saved a snapshot of less than it was given


class BackupError(RuntimeError):
    """A backup, restore or drill could not be done: what failed, and what it said."""


@dataclass(frozen=True)
class Restic:
    """A restic repository, and the file that holds its password."""

    repository: str
    password_file: Path
    executable: str = "restic"

    @classmethod
    def of(cls, backup: BackupSettings) -> Restic:
        if not backup.repository:
            raise BackupError("backup.repository is not set: there is nowhere to back up to")
        return cls(repository=backup.repository, password_file=backup.password_file)

    def environment(self) -> dict[str, str]:
        return {**os.environ, "RESTIC_REPOSITORY": self.repository, "RESTIC_PASSWORD_FILE": str(self.password_file)}

    def run(self, *arguments: str, stdin: typing.IO[bytes] | None = None) -> str:
        """Run a restic command and return what it printed; raise BackupError, with its words, if it fails."""
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [self.executable, *arguments], stdin=stdin, capture_output=True, env=self.environment(), check=False
        )
        if done.returncode != 0:
            said = done.stderr.decode(errors="replace").strip()
            raise BackupError(f"restic {arguments[0]} failed ({done.returncode}): {said}")
        return done.stdout.decode()

    def backup(self, *arguments: str, stdin: typing.IO[bytes] | None = None) -> tuple[str, bool]:
        """Run ``restic backup``; return the snapshot it made, and whether it read all it was given.

        Exit status 3 means restic could not read some of its input, and saved
        a snapshot all the same: an empty stdin is such a failure. The caller
        must forget that snapshot: it is no backup.
        """
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [self.executable, "backup", *arguments, "--json"],
            stdin=stdin,
            capture_output=True,
            env=self.environment(),
            check=False,
        )
        if done.returncode not in {0, _PARTIAL}:
            said = done.stderr.decode(errors="replace").strip()
            raise BackupError(f"restic backup failed ({done.returncode}): {said}")
        for line in reversed(done.stdout.decode().splitlines()):
            message = json.loads(line)
            if message.get("message_type") == "summary":
                return str(message["snapshot_id"]), done.returncode == 0
        raise BackupError("restic backup printed no summary")


@dataclass(frozen=True)
class Run:
    """A backup run: its id, and its two snapshots."""

    id: str
    database: str
    vault: str
    vault_path: str  # where the vault was, inside its snapshot


@dataclass(frozen=True)
class Drill:
    """What a restore drill found."""

    run: Run
    seconds: float  # how long the restore took
    revision: str | None
    rows: dict[str, int]
    vault: Report
    missing: tuple[VaultKey, ...]  # artifacts whose files the restored vault does not have

    @property
    def ok(self) -> bool:
        return self.revision == migrate.head() and self.vault.ok and not self.missing


def init(restic: Restic) -> None:
    """Make the restic repository: once, before the first run."""
    restic.run("init")


def back_up(server: DatabaseSettings, vault: Vault, restic: Restic) -> Run:
    """Back up the database, then the vault, as one run; return it.

    A run is whole or it is not kept: if any part fails, every snapshot the
    run made is forgotten before the error is raised.
    """
    run = uuid7().hex
    tags = f"{_TAG},run:{run}"
    made: list[str] = []
    try:
        database_snapshot = _back_up_database(server, restic, f"{tags},database", made)
        vault_snapshot = _back_up_vault(vault, restic, f"{tags},vault", made)
    except BaseException:
        for snapshot in made:
            with contextlib.suppress(BackupError):  # a forget that fails must not hide why the run did
                restic.run("forget", snapshot)
        raise
    return Run(id=run, database=database_snapshot, vault=vault_snapshot, vault_path=str(vault.root.resolve()))


def _back_up_vault(vault: Vault, restic: Restic, tags: str, made: list[str]) -> str:
    """Back up the vault, but for the files of puts in progress; add the snapshot to ``made``."""
    root, temporaries = vault.root.resolve(), vault.temporaries.resolve()
    snapshot, whole = restic.backup(str(root), "--exclude", str(temporaries), "--tag", tags)
    made.append(snapshot)
    if not whole:
        raise BackupError("restic could not read every file of the vault, so the run was undone")
    return snapshot


def _back_up_database(server: DatabaseSettings, restic: Restic, tags: str, made: list[str]) -> str:
    """Stream pg_dump into restic; add the snapshot to ``made`` (even a failed one: it must be forgotten)."""
    with _libpq(server) as environment, tempfile.TemporaryFile() as complaints:
        dump = subprocess.Popen(
            ["pg_dump", "--format=custom", "--no-password"],  # noqa: S607 - the client tools on PATH
            stdout=subprocess.PIPE,
            stderr=complaints,
            env=environment,
        )
        if dump.stdout is None:  # pragma: no cover - stdout=PIPE always gives one
            raise BackupError("pg_dump gave no output to read")
        try:  # our own copy of the pipe is closed before the wait: else a pg_dump left writing waits for ever
            snapshot, whole = restic.backup("--stdin", "--stdin-filename", DUMP_NAME, "--tag", tags, stdin=dump.stdout)
            made.append(snapshot)
        finally:
            dump.stdout.close()
            status = dump.wait()
        if status != 0:  # pg_dump's failure first: it is the cause, an empty stream its effect
            complaints.seek(0)
            said = complaints.read().decode(errors="replace").strip()
            raise BackupError(f"pg_dump failed ({status}), so the run was undone: {said}")
        if not whole:
            raise BackupError("restic could not read the whole dump, so the run was undone")
    return snapshot


def latest_run(restic: Restic) -> Run:
    """Return the newest run that has both its snapshots."""
    snapshots = json.loads(restic.run("snapshots", "--json", "--tag", _TAG))
    runs: dict[str, dict[str, typing.Any]] = {}
    for snapshot in snapshots:
        tags = set(snapshot.get("tags") or [])
        run = next((tag.removeprefix("run:") for tag in tags if tag.startswith("run:")), None)
        part = "database" if "database" in tags else "vault" if "vault" in tags else None
        if run is not None and part is not None:
            runs.setdefault(run, {})[part] = snapshot
    whole = [parts for parts in runs.values() if {"database", "vault"} <= parts.keys()]
    if not whole:
        raise BackupError("the repository holds no whole run: back up first")
    newest = max(whole, key=lambda parts: parts["vault"]["time"])
    run = next(tag.removeprefix("run:") for tag in newest["vault"]["tags"] if tag.startswith("run:"))
    return Run(
        id=run, database=newest["database"]["id"], vault=newest["vault"]["id"], vault_path=newest["vault"]["paths"][0]
    )


def drill(server: DatabaseSettings, restic: Restic, *, keep: Path | None = None) -> Drill:
    """Restore the newest run into a scratch database and directory, check it, and clean up.

    ``server`` must be a superuser's: the drill makes a database, and the dump
    creates the vector extension in it. With ``keep``, the restored vault stays
    there for inspection; the scratch database is always dropped.
    """
    run = latest_run(restic)
    name = f"alfred_drill_{uuid7().hex}"
    admin = database.engine(server).execution_options(isolation_level="AUTOCOMMIT")
    quoted = admin.dialect.identifier_preparer.quote(name)
    with contextlib.ExitStack() as cleanup:
        directory = keep or Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="alfred-drill-")))
        with admin.connect() as connection:
            connection.execute(sa.text(f"CREATE DATABASE {quoted} TEMPLATE template0"))
        cleanup.callback(_drop, admin, quoted)
        started = time.monotonic()
        _restore(server, name, run, restic, directory / "vault")
        seconds = time.monotonic() - started
        restored = database.engine(server, database=name)
        cleanup.callback(restored.dispose)
        revision = migrate.current(restored)
        with restored.connect() as connection:
            rows = {table: connection.execute(sa.select(sa.func.count()).select_from(sa.table(table))).scalar_one()
                    for table in sorted(schema.metadata.tables)}  # fmt: skip
            keys = connection.execute(sa.select(schema.artifact.c.vault_key).distinct()).scalars().all()
        vault = Vault(directory / "vault")
        report = vault.check()
        missing = tuple(sorted(VaultKey(key) for key in keys if not vault.has(VaultKey(key))))
    return Drill(run=run, seconds=seconds, revision=revision, rows=rows, vault=report, missing=missing)


def _restore(server: DatabaseSettings, name: str, run: Run, restic: Restic, vault_into: Path) -> None:
    with _libpq(dataclasses.replace(server, name=name)) as environment, tempfile.TemporaryFile() as complaints:
        dumped = subprocess.Popen(  # noqa: S603 - fixed arguments, no shell
            [restic.executable, "dump", run.database, DUMP_NAME], stdout=subprocess.PIPE, env=restic.environment()
        )
        restore = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            ["pg_restore", "--no-owner", "--exit-on-error", "--no-password", "--dbname", name],  # noqa: S607
            stdin=dumped.stdout,
            stderr=complaints,
            env=environment,
            check=False,
        )
        if dumped.stdout is not None:  # closed before the wait, as in back_up: no writer is left blocked
            dumped.stdout.close()
        if dumped.wait() != 0 or restore.returncode != 0:
            complaints.seek(0)
            said = complaints.read().decode(errors="replace").strip()
            raise BackupError(f"the database did not restore (pg_restore {restore.returncode}): {said}")
    restic.run("restore", f"{run.vault}:{run.vault_path}", "--target", str(vault_into))


def _drop(admin: sa.Engine, quoted: str) -> None:
    with admin.connect() as connection:
        connection.execute(sa.text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
    admin.dispose()


@contextlib.contextmanager
def _libpq(server: DatabaseSettings) -> Generator[dict[str, str]]:
    """Yield the environment the client tools reach ``server`` with.

    The password goes in a passfile of the run's own, readable by its owner
    alone, never in PGPASSWORD: libpq's documentation warns that other users
    may read a process's environment.
    """
    environment = {
        **os.environ,
        "PGHOST": server.host,
        "PGPORT": str(server.port),
        "PGUSER": server.user,
        "PGDATABASE": server.name,
    }
    with tempfile.TemporaryDirectory(prefix="alfred-libpq-") as private:
        if server.password:
            passfile = Path(private) / "pgpass"
            line = ":".join(_escape(part) for part in ("*", "*", "*", server.user, server.password.reveal()))
            passfile.touch(mode=0o600)
            passfile.write_text(line + "\n", encoding="utf-8")
            environment["PGPASSFILE"] = str(passfile)
        yield environment


def _escape(field: str) -> str:
    """Escape a .pgpass field: a backslash or a colon in it is preceded by a backslash."""
    return field.replace("\\", "\\\\").replace(":", "\\:")


# ---- the command ----------------------------------------------------------------------------


_TOOLS = {"init": ("restic",), "run": ("restic", "pg_dump"), "drill": ("restic", "pg_restore")}


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``init``, ``run`` or ``drill`` with the settings the layers give: 0 done, 1 drill failed, 2 error."""
    parser = argparse.ArgumentParser(
        prog="python -m alfred.store.backup", description="Back up Alfred, or prove that its backups restore."
    )
    parser.add_argument("command", choices=sorted(_TOOLS))
    parser.add_argument("--config", type=Path, help="alfred.toml")
    parser.add_argument("--secrets", type=Path, help="the decrypted secrets file")
    parser.add_argument("--keep", type=Path, help="drill: keep the restored vault here")
    arguments = parser.parse_args(argv)
    try:
        return _command(arguments.command, arguments)
    except (BackupError, settings_module.SettingsError) as error:
        sys.stderr.write(f"{arguments.command} failed: {error}\n")
        return 2


def _command(command: str, arguments: argparse.Namespace) -> int:
    for tool in _TOOLS[command]:
        if shutil.which(tool) is None:
            raise BackupError(f"{tool} is not on PATH (for pg_*, the client tools of the server's major version)")
    loaded: Settings = settings_module.load(file=arguments.config, secrets=arguments.secrets).settings
    restic = Restic.of(loaded.backup)
    if command == "init":
        init(restic)
        _say(f"made the restic repository {restic.repository}")
        return 0
    if command == "run":
        run = back_up(loaded.database, Vault(loaded.vault.root), restic)
        _say(f"run {run.id}: database {run.database[:8]}, vault {run.vault[:8]}")
        return 0
    result = drill(loaded.database, restic, keep=arguments.keep)
    _say(
        f"drill of run {result.run.id}: restored in {result.seconds:.1f} s; revision {result.revision}; "
        f"{sum(result.rows.values())} rows; {result.vault.files} files, {result.vault.size} bytes; "
        f"{len(result.vault.problems)} vault problems; {len(result.missing)} artifacts without their file"
    )
    return 0 if result.ok else 1


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
