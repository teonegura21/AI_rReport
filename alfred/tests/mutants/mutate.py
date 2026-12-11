"""Mutation testing for Alfred's Python and SQL: put a bug back on purpose, and check that a test catches it.

The Python sibling of native/scripts/mutate.py, with the same specs and the
same verdicts, running pytest instead of a GoogleTest binary. Each mutant
removes or bends one rule (a label floor, a refusal, a range bound, an fsync)
and names the test that must fail without it:

  KILLED                 the named test failed (with any others)
  KILLED (other tests)   tests failed, but not the named one
  KILLED (timeout)       the run hung
  SURVIVED               every test passed: no test guards the rule
  PATTERN NOT FOUND, AMBIGUOUS
                         the edit's text is not in its file exactly once

A mutant of the migration's SQL works like any other: each run builds its
template database from the migration file as it is on disk, mutant and all.
Every file is restored after each mutant, and checked byte for byte at the
end, whatever happens. Never run two at once.

A spec (tests/mutants/*.toml), its paths relative to alfred/:

    tests   = ["tests/test_labels_in_the_database.py"]   # what pytest runs
    options = ["--postgres"]                              # and how
    timeout = 300

    [[mutant]]
    name   = "lowering-allowed"
    file   = "src/alfred/store/migrations/versions/m0001_schema.up.sql"
    expect = "test_a_label_never_falls"                   # the test that guards it
      [[mutant.edit]]
      from = '''IF NEW.label < OLD.label THEN'''
      to   = '''IF false THEN'''

Usage, from the repository's root:
    uv run --no-sync python alfred/tests/mutants/mutate.py alfred/tests/mutants/labels.toml [name ...]

Exits 0 when every mutant run was killed by its named test, 1 otherwise.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import tomllib
import typing
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

ALFRED = Path(__file__).resolve().parents[2]  # alfred/: what every path in a spec is relative to


@dataclass(frozen=True)
class Edit:
    """One edit of a mutant: this text, exactly once in its file, becomes that."""

    old: str
    new: str


@dataclass(frozen=True)
class Mutant:
    """A bug put back on purpose: its name, its file, its edits, and the test that must catch it."""

    name: str
    file: str
    expect: str
    edits: tuple[Edit, ...]


@dataclass(frozen=True)
class Spec:
    """A spec: what pytest runs, how, for how long at most, and the mutants."""

    tests: tuple[str, ...]
    options: tuple[str, ...]
    timeout: int
    mutants: tuple[Mutant, ...]


class SpecError(ValueError):
    """A spec that cannot be run as written."""


def load_spec(text: str) -> Spec:
    """Parse a spec's TOML text; raise SpecError naming what is wrong."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise SpecError(f"not TOML: {error}") from error
    tests, options = document.get("tests"), document.get("options", [])
    if not _strings(tests) or not tests:
        raise SpecError("'tests' must be a list of the test files pytest runs")
    if not _strings(options):
        raise SpecError("'options' must be a list of pytest's options")
    timeout = document.get("timeout", 600)
    if not isinstance(timeout, int) or timeout < 1:
        raise SpecError("'timeout' must be a whole number of seconds, at least 1")
    mutants: list[Mutant] = []
    for index, entry in enumerate(typing.cast("list[dict[str, typing.Any]]", document.get("mutant", []))):
        where = f"mutant #{index + 1}"
        for key in ("name", "file", "expect"):
            if not isinstance(entry.get(key), str) or not entry[key]:
                raise SpecError(f"{where}: '{key}' must be a non-empty string")
        if any(mutant.name == entry["name"] for mutant in mutants):
            raise SpecError(f"{where}: the name '{entry['name']}' is used twice")
        edits = [Edit(edit.get("from", ""), edit.get("to", "")) for edit in entry.get("edit", [])]
        if not edits or any(not edit.old or edit.old == edit.new for edit in edits):
            raise SpecError(f"{where} ('{entry['name']}'): each [[mutant.edit]] must change some 'from' text")
        mutants.append(Mutant(entry["name"], entry["file"], entry["expect"], tuple(edits)))
    return Spec(tuple(tests), tuple(options), timeout, tuple(mutants))


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in typing.cast("list[object]", value))


def apply_edits(text: str, edits: Sequence[Edit]) -> tuple[str | None, str]:
    """Return the text with each edit made, in order; or None, and why not.

    An edit must find its text exactly once: an ambiguous one could mutate a
    copy that is not the code under test.
    """
    for edit in edits:
        count = text.count(edit.old)
        if count != 1:
            verdict = "PATTERN NOT FOUND" if count == 0 else f"AMBIGUOUS ({count}x)"
            return None, f"{verdict}: {edit.old[:70]!r}"
        text = text.replace(edit.old, edit.new, 1)
    return text, ""


def failed_tests(report: str) -> list[str]:
    """Return the names of the test functions a JUnit report says failed or errored, each once, sorted.

    A parametrized test is named without its parameters: "test_x[a-b]" fails "test_x".
    """
    failed: set[str] = set()
    for case in ET.fromstring(report).iter("testcase"):  # noqa: S314 - our own pytest's report, not a stranger's
        if case.find("failure") is not None or case.find("error") is not None:
            failed.add(case.get("name", "").split("[", 1)[0])
    return sorted(failed)


def verdict(returncode: int, failed: Sequence[str], expect: str) -> str:
    """Say what a mutant's run means for the test that claims to guard it."""
    if returncode == 0:
        return "SURVIVED"
    return "KILLED" if expect in failed else "KILLED (other tests)"


def run_mutant(spec: Spec, mutant: Mutant) -> tuple[str, str]:
    """Apply one mutant, run its tests, restore its file; return the verdict and the tests that failed."""
    path = ALFRED / mutant.file
    original = path.read_bytes()
    mutated, why = apply_edits(original.decode(), mutant.edits)
    if mutated is None:
        return why.split(":", 1)[0], why.split(":", 1)[1].strip()
    try:
        path.write_text(mutated, encoding="utf-8")
        with tempfile.TemporaryDirectory() as scratch:
            report = Path(scratch) / "report.xml"
            command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"]
            try:
                done = subprocess.run(  # noqa: S603 - our own interpreter, fixed arguments
                    [*command, *spec.options, *spec.tests],
                    cwd=ALFRED,
                    capture_output=True,
                    timeout=spec.timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return "KILLED (timeout)", ""
            failed = failed_tests(report.read_text(encoding="utf-8")) if report.exists() else []
            return verdict(done.returncode, failed, mutant.expect), ", ".join(failed)
    finally:
        path.write_bytes(original)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path)
    parser.add_argument("names", nargs="*", help="run only these mutants")
    arguments = parser.parse_args(argv)
    spec = load_spec(arguments.spec.read_text(encoding="utf-8"))
    if unknown := set(arguments.names) - {mutant.name for mutant in spec.mutants}:
        sys.stderr.write(f"no such mutant: {', '.join(sorted(unknown))}\n")
        return 2
    chosen = [mutant for mutant in spec.mutants if not arguments.names or mutant.name in arguments.names]
    originals = {ALFRED / mutant.file: (ALFRED / mutant.file).read_bytes() for mutant in chosen}
    results: list[tuple[str, str, str]] = []
    try:
        for mutant in chosen:
            outcome, detail = run_mutant(spec, mutant)
            results.append((mutant.name, outcome, detail))
            sys.stdout.write(f"{mutant.name:<40}  {outcome:<22} {detail}\n")
            sys.stdout.flush()
    finally:
        for path, original in originals.items():
            path.write_bytes(original)
            if path.read_bytes() != original:  # pragma: no cover - a write that did not take
                raise SystemExit(f"{path} was not restored")
    survived = [name for name, outcome, _ in results if outcome != "KILLED"]
    sys.stdout.write(f"\n{len(results) - len(survived)} of {len(results)} killed by the test that claims them\n")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
