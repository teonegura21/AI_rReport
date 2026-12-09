"""Sensitivity labels (alfred.core.labels): an order, its join, and the one way out."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred.core.labels import Label, derived, may_leave_the_box

labels = st.sampled_from(Label)


def test_labels_are_ordered_public_personal_secret() -> None:
    assert [label.rank for label in (Label.PUBLIC, Label.PERSONAL, Label.SECRET)] == [0, 1, 2]


def test_the_store_keeps_a_label_by_its_lowercase_name() -> None:
    assert [label.value for label in Label] == ["public", "personal", "secret"]


def test_one_personal_source_makes_the_whole_personal() -> None:
    assert derived(Label.PUBLIC, Label.PUBLIC, Label.PERSONAL) is Label.PERSONAL
    assert derived(Label.PERSONAL, Label.SECRET) is Label.SECRET
    assert derived(Label.PUBLIC) is Label.PUBLIC


@given(st.lists(labels, min_size=1))
def test_what_is_derived_carries_the_highest_label_of_its_sources(sources: list[Label]) -> None:
    label = derived(*sources)
    assert label in sources
    assert all(label.rank >= source.rank for source in sources)


@given(labels, labels, labels)
def test_deriving_is_a_join(a: Label, b: Label, c: Label) -> None:
    assert derived(a, b) is derived(b, a), "in any order"
    assert derived(derived(a, b), c) is derived(a, derived(b, c)), "in any grouping"
    assert derived(a, a) is a, "a source twice is the source"


@given(st.lists(labels, min_size=1), labels)
def test_another_source_never_lowers_the_label(sources: list[Label], another: Label) -> None:
    assert derived(*sources, another).rank >= derived(*sources).rank


def test_what_is_derived_from_nothing_fails_closed() -> None:
    # The type checker refuses this call already; here is what a caller that slips past it meets.
    with pytest.raises(TypeError):
        derived()  # pyright: ignore[reportCallIssue]


def test_only_public_items_may_leave_the_box() -> None:
    assert [label for label in Label if may_leave_the_box(label)] == [Label.PUBLIC]
