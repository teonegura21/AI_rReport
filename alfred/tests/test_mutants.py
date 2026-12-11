"""The mutation specs (tests/mutants) still fit the code, and their runner reads specs and reports right.

Running the mutants takes minutes and a Postgres, so it is done by hand when a
rule changes (docs/roadmap.md). This test is the fast half, in every run: a
spec whose edit no longer finds its code, or whose test no longer exists,
would only say so when someone next ran it.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import typing
from pathlib import Path

import pytest

if typing.TYPE_CHECKING:
    from types import ModuleType

MUTANTS = Path(__file__).parent / "mutants"
ALFRED = Path(__file__).parents[1]


def _runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mutate", MUTANTS / "mutate.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["mutate"] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


mutate = _runner()
SPECS = sorted(MUTANTS.glob("*.toml"))


@pytest.mark.parametrize("path", SPECS, ids=[path.stem for path in SPECS])
def test_every_mutant_still_finds_its_code_and_its_test(path: Path) -> None:
    spec = mutate.load_spec(path.read_text(encoding="utf-8"))
    tests = "\n".join((ALFRED / test).read_text(encoding="utf-8") for test in spec.tests)
    for mutant in spec.mutants:
        source = (ALFRED / mutant.file).read_text(encoding="utf-8")
        mutated, why = mutate.apply_edits(source, mutant.edits)
        assert mutated is not None, f"{path.stem}/{mutant.name}: {why}"
        assert re.search(rf"^(async )?def {re.escape(mutant.expect)}\(", tests, re.MULTILINE), (
            f"{path.stem}/{mutant.name}: no test is called {mutant.expect}"
        )


def test_there_are_specs_and_each_names_its_mutants_once() -> None:
    names = [(path.stem, mutant.name) for path in SPECS for mutant in mutate.load_spec(path.read_text()).mutants]
    assert len(names) >= 60
    assert len(set(names)) == len(names)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("tests = 1", "'tests' must be a list"),
        ('tests = ["t.py"]\noptions = "x"', "'options' must be a list"),
        ('tests = ["t.py"]\ntimeout = 0', "'timeout' must be a whole number"),
        ('tests = ["t.py"]\n[[mutant]]\nname = "a"\nfile = "f"', "'expect' must be a non-empty string"),
        ('tests = ["t.py"]\n[[mutant]]\nname = "a"\nfile = "f"\nexpect = "t"', "must change some 'from' text"),
        (
            (
                'tests = ["t.py"]\n'
                '[[mutant]]\nname = "a"\nfile = "f"\nexpect = "t"\n[[mutant.edit]]\nfrom = "x"\nto = "y"\n'
                '[[mutant]]\nname = "a"\nfile = "f"\nexpect = "t"\n[[mutant.edit]]\nfrom = "x"\nto = "y"'
            ),
            "used twice",
        ),
        ("tests = [", "not TOML"),
    ],
)
def test_a_spec_that_cannot_run_is_refused(text: str, message: str) -> None:
    with pytest.raises(mutate.SpecError, match=re.escape(message)):
        mutate.load_spec(text)


def test_an_edit_must_find_its_text_exactly_once() -> None:
    edit = mutate.Edit
    assert mutate.apply_edits("a b c", [edit("b", "x")]) == ("a x c", "")
    assert mutate.apply_edits("a b b", [edit("b", "x")])[1].startswith("AMBIGUOUS (2x)")
    assert mutate.apply_edits("a b c", [edit("z", "x")])[1].startswith("PATTERN NOT FOUND")


def test_the_report_names_each_failed_test_once_without_its_parameters() -> None:
    report = """<testsuites><testsuite>
      <testcase classname="tests.t" name="test_a"><failure/></testcase>
      <testcase classname="tests.t" name="test_b[one]"><error/></testcase>
      <testcase classname="tests.t" name="test_b[two]"><failure/></testcase>
      <testcase classname="tests.t" name="test_c"/>
    </testsuite></testsuites>"""
    assert mutate.failed_tests(report) == ["test_a", "test_b"]
    assert mutate.verdict(0, [], "test_a") == "SURVIVED"
    assert mutate.verdict(1, ["test_a"], "test_a") == "KILLED"
    assert mutate.verdict(1, ["test_b"], "test_a") == "KILLED (other tests)"
