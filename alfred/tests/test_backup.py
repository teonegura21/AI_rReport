"""Backups (alfred.store.backup): a run is two snapshots, a failed dump is none, and the drill restores whole.

These need Postgres (--postgres), its client tools of the server's major
version, and restic, all on PATH: CI installs them.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import typing

import pytest
import sqlalchemy as sa

from alfred.core.labels import Label
from alfred.store import backup, schema, sources
from alfred.store.artifacts import add_artifact
from alfred.store.backup import BackupError, Restic
from alfred.store.vault import Fault, Vault, VaultKey
from alfred.store.vocabulary import ArtifactKind, CaptureVia, SourceKind

if typing.TYPE_CHECKING:
    from pathlib import Path

    from alfred.core.settings import DatabaseSettings

pytestmark = pytest.mark.postgres

SHARED = sources.NewCapture(via=CaptureVia.PWA, device="laptop", captured_at=dt.datetime(2026, 12, 11, tzinfo=dt.UTC))


@pytest.fixture
def restic(tmp_path: Path) -> Restic:
    password = tmp_path / "restic-password"
    password.write_text("a passphrase for tests only\n")
    password.chmod(0o600)
    repository = Restic(repository=str(tmp_path / "repository"), password_file=password)
    backup.init(repository)
    return repository


@pytest.fixture
def vault(tmp_path: Path) -> Vault:
    return Vault(tmp_path / "vault")


def capture_with_file(db: sa.Engine, vault: Vault, uri: str, content: bytes) -> VaultKey:
    """Capture a page whose original the vault keeps, recorded as its artifact."""
    stored = vault.put_bytes(content)
    with db.begin() as connection:
        source = sources.capture(
            connection, sources.NewSource(kind=SourceKind.WEB, label=Label.PUBLIC, uri=uri), SHARED
        )
        add_artifact(
            connection,
            source_id=source.source_id,
            kind=ArtifactKind.ORIGINAL,
            stored=stored,
            mime="text/html",
            produced_by="test@1",
        )
    return stored.key


def of(server: DatabaseSettings, db: sa.Engine) -> DatabaseSettings:
    """Return the settings that reach the test's own database."""
    return dataclasses.replace(server, name=db.url.database or "")


def test_a_run_restores_whole(db: sa.Engine, server: DatabaseSettings, vault: Vault, restic: Restic) -> None:
    capture_with_file(db, vault, "https://example.com/talk", b"<html>a talk</html>")
    vault.put_bytes(b"a file no artifact names yet")
    run = backup.back_up(of(server, db), vault, restic)

    drilled = backup.drill(server, restic)
    assert drilled.run == run
    assert drilled.ok, drilled
    assert (drilled.rows["source"], drilled.rows["artifact"], drilled.rows["capture"]) == (1, 1, 1)
    assert (drilled.vault.files, drilled.missing) == (2, ()), "both files, and the artifact's among them"
    assert drilled.seconds > 0
    with db.connect() as connection:  # the drill's scratch database is gone again
        left = connection.execute(sa.text("SELECT count(*) FROM pg_database WHERE datname LIKE 'alfred_drill_%'"))
        assert left.scalar_one() == 0


def test_a_dump_that_fails_is_no_backup(server: DatabaseSettings, vault: Vault, restic: Restic) -> None:
    nowhere = dataclasses.replace(server, name="no_such_database")
    with pytest.raises(BackupError, match=r"pg_dump failed .* so the run was undone"):
        backup.back_up(nowhere, vault, restic)
    assert json.loads(restic.run("snapshots", "--json")) == []


def test_the_drill_finds_what_is_missing_or_damaged(
    db: sa.Engine, server: DatabaseSettings, vault: Vault, restic: Restic
) -> None:
    kept = capture_with_file(db, vault, "https://example.com/a", b"kept, then damaged")
    lost = capture_with_file(db, vault, "https://example.com/b", b"lost before the run")
    vault.path(lost).unlink()
    damaged = vault.path(kept)
    damaged.chmod(0o600)
    damaged.write_bytes(b"bit rot")
    damaged.chmod(0o400)
    backup.back_up(of(server, db), vault, restic)

    drilled = backup.drill(server, restic)
    assert not drilled.ok
    assert drilled.missing == (lost,)
    assert [problem.fault for problem in drilled.vault.problems] == [Fault.DAMAGED]


def test_the_newest_whole_run_is_the_one_restored(
    db: sa.Engine, server: DatabaseSettings, vault: Vault, restic: Restic, tmp_path: Path
) -> None:
    capture_with_file(db, vault, "https://example.com/first", b"first")
    backup.back_up(of(server, db), vault, restic)
    capture_with_file(db, vault, "https://example.com/second", b"second")
    newest = backup.back_up(of(server, db), vault, restic)
    half = tmp_path / "half.pgdump"  # a run whose vault snapshot never came: not whole, so never chosen
    half.write_bytes(b"not a dump")
    with half.open("rb") as stdin:
        restic.run(
            "backup", "--stdin", "--stdin-filename", backup.DUMP_NAME, "--tag", "alfred,run:half,database", stdin=stdin
        )

    assert backup.latest_run(restic) == newest
    drilled = backup.drill(server, restic)
    assert (drilled.ok, drilled.rows["source"], drilled.vault.files) == (True, 2, 2)


def test_the_command_runs_each_step_and_says_why_it_cannot(
    db: sa.Engine,
    server: DatabaseSettings,
    vault: Vault,
    restic: Restic,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capture_with_file(db, vault, "https://example.com/c", b"by the command")
    repository = tmp_path / "by-the-command"
    monkeypatch.setenv("ALFRED_BACKUP__REPOSITORY", str(repository))
    monkeypatch.setenv("ALFRED_BACKUP__PASSWORD_FILE", str(restic.password_file))
    monkeypatch.setenv("ALFRED_VAULT__ROOT", str(vault.root))
    monkeypatch.setenv("ALFRED_DATABASE__NAME", db.url.database or "")
    assert backup.main(["init"]) == 0
    assert backup.main(["run"]) == 0
    monkeypatch.setenv("ALFRED_DATABASE__NAME", server.name)  # the drill signs in to the maintenance database
    assert backup.main(["drill"]) == 0
    said = capsys.readouterr().out
    assert "made the restic repository" in said
    assert "0 vault problems; 0 artifacts without their file" in said

    monkeypatch.setenv("ALFRED_BACKUP__REPOSITORY", "")
    assert backup.main(["run"]) == 2
    assert "backup.repository is not set" in capsys.readouterr().err
    with db.connect() as connection:  # what was backed up was this database
        assert connection.execute(sa.select(sa.func.count()).select_from(schema.source)).scalar_one() == 1
