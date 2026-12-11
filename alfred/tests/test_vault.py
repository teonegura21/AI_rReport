"""The vault (alfred.store.vault): content-addressed, atomic, durable, owner-only, self-checking."""

from __future__ import annotations

import array
import os
import stat
import tempfile
import threading
import time
import typing
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred.store.vault import Fault, NotInVaultError, Outcome, Problem, Vault, VaultKey
from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    from collections.abc import Iterator

EMPTY = "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262"  # BLAKE3 of no bytes


def blake3(data: bytes) -> str:
    hasher = Blake3()
    hasher.update(data)
    return hasher.hexdigest()


def damage(path: Path) -> None:
    """Flip the first byte of a kept file, as bit rot would."""
    path.chmod(0o600)
    data = bytearray(path.read_bytes())
    data[0] ^= 0xFF
    path.write_bytes(bytes(data))
    path.chmod(0o400)


@pytest.fixture
def vault(tmp_path: Path) -> Vault:
    return Vault(tmp_path / "vault")


# --- put and read -------------------------------------------------------------------------


def test_bytes_are_kept_under_their_blake3(vault: Vault) -> None:
    stored = vault.put_bytes(b"hello")
    assert stored.key == blake3(b"hello")
    assert (stored.size, stored.outcome) == (5, Outcome.ADDED)
    assert vault.path(stored.key) == vault.root / stored.key[:2] / stored.key[2:4] / stored.key
    with vault.open(stored.key) as kept:
        assert kept.read() == b"hello"


def test_files_are_read_only_and_for_their_owner_alone(vault: Vault) -> None:
    key = vault.put_bytes(b"a voice note").key
    path = vault.path(key)
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    for directory in (path.parent, path.parent.parent, vault.root / "tmp"):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_the_same_bytes_are_kept_once(vault: Vault) -> None:
    first = vault.put_bytes(b"twice")
    second = vault.put(iter([b"tw", b"ice"]))
    assert (first.key, second.key) == (first.key, first.key)
    assert second.outcome is Outcome.PRESENT
    assert vault.check().files == 1


def test_no_bytes_are_bytes_too(vault: Vault) -> None:
    stored = vault.put_bytes(b"")
    assert (stored.key, stored.size) == (EMPTY, 0)
    assert vault.verify(stored.key)


def test_chunks_may_be_any_buffer_and_wide_items_are_kept_as_bytes(vault: Vault) -> None:
    words = array.array("H", [0x6261, 0x6463])  # 4 bytes, in the machine's byte order
    stored = vault.put([b"x", bytearray(b"y"), memoryview(b"__z")[2:], words])
    assert stored.key == blake3(b"xyz" + words.tobytes())
    assert stored.size == 7


def test_a_file_is_streamed_in(vault: Vault, tmp_path: Path) -> None:
    data = os.urandom(3 * (1 << 20) + 17)  # more than three 1 MiB reads, and a ragged end
    source = tmp_path / "talk.opus"
    source.write_bytes(data)
    stored = vault.put_file(source)
    assert (stored.key, stored.size) == (blake3(data), len(data))
    assert vault.path(stored.key).read_bytes() == data


@given(chunks=st.lists(st.binary(max_size=300), max_size=6))
def test_what_is_put_is_what_is_read(chunks: list[bytes]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        vault = Vault(Path(directory))
        key = vault.put(chunks).key
        whole = b"".join(chunks)
        assert key == blake3(whole)
        assert vault.path(key).read_bytes() == whole


# --- atomic and durable ---------------------------------------------------------------------


def test_a_put_that_fails_keeps_nothing(vault: Vault) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"the first half"
        raise ConnectionResetError

    with pytest.raises(ConnectionResetError):
        vault.put(chunks())
    report = vault.check(grace=0)
    assert (report.files, report.problems) == (0, ())
    assert list((vault.root / "tmp").iterdir()) == []


def test_a_put_reaches_the_disk_name_and_all(vault: Vault, monkeypatch: pytest.MonkeyPatch) -> None:
    synced: list[Path] = []
    fsync = os.fsync

    def recording(descriptor: int) -> None:
        synced.append(Path(f"/proc/self/fd/{descriptor}").readlink())
        fsync(descriptor)

    monkeypatch.setattr(os, "fsync", recording)
    root = vault.root.resolve()  # /proc names the real path
    path = vault.path(vault.put_bytes(b"durable").key).resolve()
    temporary = next(p for p in synced if p.parent == root / "tmp")
    # Each new directory's name, in its parent; the file's bytes; its name, after the rename.
    assert synced == [root.parent, root, temporary, root, path.parent.parent, path.parent]

    synced.clear()
    again = vault.path(vault.put_bytes(b"durable, and new").key).resolve()
    assert synced[0].parent == root / "tmp", "the bytes first"
    assert synced[-1] == again.parent, "the name last, once renamed"


# --- reading what is not there ---------------------------------------------------------------


def test_a_key_the_vault_does_not_keep(vault: Vault) -> None:
    missing = VaultKey(blake3(b"never put"))
    assert not vault.has(missing)
    with pytest.raises(NotInVaultError, match="keeps nothing under"):
        vault.open(missing)
    with pytest.raises(NotInVaultError):
        vault.verify(missing)


@pytest.mark.parametrize("text", ["", "abc", EMPTY.upper(), EMPTY[:-1], EMPTY + "0", "g" * 64, f" {EMPTY[1:]}"])
def test_only_64_lowercase_hex_characters_are_a_key(text: str) -> None:
    with pytest.raises(ValueError, match="64 lowercase hex characters"):
        VaultKey(text)


def test_a_key_is_a_str() -> None:
    key = VaultKey(EMPTY)
    assert isinstance(key, str)
    assert key == EMPTY
    assert repr(key) == f"VaultKey('{EMPTY}')"


# --- damage, and healing ------------------------------------------------------------------------


def test_verify_notices_damage(vault: Vault) -> None:
    key = vault.put_bytes(b"precious").key
    assert vault.verify(key)
    damage(vault.path(key))
    assert not vault.verify(key)
    assert vault.check().problems == (Problem(vault.path(key), Fault.DAMAGED),)


def test_a_duplicate_heals_a_damaged_copy(vault: Vault) -> None:
    key = vault.put_bytes(b"precious").key
    damage(vault.path(key))
    assert vault.put_bytes(b"precious").outcome is Outcome.HEALED
    assert vault.verify(key)
    assert stat.S_IMODE(vault.path(key).stat().st_mode) == 0o400
    assert vault.check().ok


def test_a_check_without_rehash_reads_names_not_bytes(vault: Vault) -> None:
    key = vault.put_bytes(b"precious").key
    damage(vault.path(key))
    assert vault.check(rehash=False).ok
    assert not vault.check(rehash=True).ok


# --- the layout ---------------------------------------------------------------------------------


def test_check_reports_what_the_layout_does_not_explain(vault: Vault) -> None:
    kept = vault.path(vault.put_bytes(b"kept").key)
    moved_key = vault.put_bytes(b"moved").key
    misplaced = vault.root / "00" / "00" / moved_key
    misplaced.parent.mkdir(parents=True)
    vault.path(moved_key).rename(misplaced)
    stray_at_root = vault.root / "notes.txt"
    stray_at_root.write_text("not mine")
    stray_inside = kept.parent / "README"
    stray_inside.write_text("nor this")
    stray_depth = kept.parent.parent / kept.name  # a kept name, one level too high
    stray_depth.write_bytes(b"kept")
    link = kept.parent / ("f" * 64)
    link.symlink_to(kept)
    old = vault.root / "tmp" / "put-crashed"
    old.write_bytes(b"half")
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    (vault.root / "tmp" / "put-running").write_bytes(b"in progress")

    report = vault.check()
    assert set(report.problems) == {
        Problem(misplaced, Fault.MISPLACED),
        Problem(stray_at_root, Fault.STRAY),
        Problem(stray_inside, Fault.STRAY),
        Problem(stray_depth, Fault.STRAY),
        Problem(link, Fault.STRAY),
        Problem(old, Fault.LEFTOVER),
    }
    assert list(report.problems) == sorted(report.problems, key=lambda problem: problem.path)
    assert (report.files, report.size) == (1, len(b"kept"))


def test_a_vault_not_yet_made_is_empty_and_whole(tmp_path: Path) -> None:
    report = Vault(tmp_path / "nothing here").check()
    assert (report.files, report.size, report.ok) == (0, 0, True)


# --- threads ------------------------------------------------------------------------------------


def test_threads_may_share_a_vault(vault: Vault) -> None:
    contents = [os.urandom(50_000) for _ in range(6)]
    keys: list[str] = []
    lock = threading.Lock()

    def work(offset: int) -> None:
        for step in range(12):
            key = vault.put_bytes(contents[(offset + step) % len(contents)]).key
            with lock:
                keys.append(key)

    threads = [threading.Thread(target=work, args=(offset,)) for offset in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert set(keys) == {blake3(content) for content in contents}
    report = vault.check(grace=0)
    assert (report.files, report.ok) == (len(contents), True)


def test_the_command_reports_and_fails_on_a_problem(
    vault: Vault, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from alfred.store import vault as module  # noqa: PLC0415 - the module, for its command

    key = vault.put_bytes(b"checked by the command").key
    monkeypatch.setenv("ALFRED_VAULT__ROOT", str(vault.root))
    assert module.main(["check"]) == 0
    assert capsys.readouterr().out == f"{vault.root}: 1 files, 22 bytes, 0 problems\n"
    damage(vault.path(key))
    assert module.main(["check", "--quick"]) == 0, "names and places are right: only a re-read sees damage"
    assert module.main(["check"]) == 1
    assert f"damaged: {vault.path(key)}" in capsys.readouterr().out
