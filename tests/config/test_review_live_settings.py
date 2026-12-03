"""Live settings updates respect declared types, presence, and restart policy."""

from typing import Literal

import pytest

from petasos.config.schema import apply_live, describe, evolve, from_mapping, section, setting


@section
class UpdateValues:
    live: int = setting(default=1, help="A live value.")
    fixed: int = setting(default=1, help="A restart value.", restart=True)


@section
class UpdateGroup:
    values: UpdateValues = setting(default=UpdateValues(), help="Nested values.")
    live: int = setting(default=1, help="A group value.")


@section
class GroupSettings:
    fixed: UpdateGroup = setting(default=UpdateGroup(), help="Restart group.", restart=True)
    live: UpdateGroup = setting(default=UpdateGroup(), help="Live group.")
    other: int = setting(default=1, help="An unrelated value.")


def test_restart_group_covers_descendants_in_describe() -> None:
    policy = {row.path: row.restart for row in describe(GroupSettings)}

    assert policy == {
        "fixed": True,
        "fixed.values": True,
        "fixed.values.live": True,
        "fixed.values.fixed": True,
        "fixed.live": True,
        "live": False,
        "live.values": False,
        "live.values.live": False,
        "live.values.fixed": True,
        "live.live": False,
        "other": False,
    }


def test_restart_group_retains_all_children_and_reports_changed_leaves() -> None:
    current = GroupSettings()
    changes = {"values": {"live": 2, "fixed": 2}, "live": 2}
    proposed = evolve(current, {"fixed": changes, "live": changes, "other": 2})

    updated, result = apply_live(current, proposed)

    assert updated.fixed == current.fixed
    assert updated.live.values.live == 2
    assert updated.live.values.fixed == 1
    assert updated.live.live == 2
    assert updated.other == 2
    assert result.applied == ("live.values.live", "live.live", "other")
    assert result.restart_required == (
        "fixed.values.live",
        "fixed.values.fixed",
        "fixed.live",
        "live.values.fixed",
    )


def test_unchanged_restart_group_reports_nothing() -> None:
    current = GroupSettings()

    updated, result = apply_live(current, GroupSettings())

    assert updated is current
    assert result.applied == ()
    assert result.restart_required == ()


@section
class ChoiceSettings:
    live: Literal[True, 1, False, 0, 2, "auto"] = setting(default=True, help="A live choice.")
    fixed: Literal[True, 1, False, 0, 2, "auto"] = setting(
        default=True, help="A restart choice.", restart=True
    )


@pytest.mark.parametrize("old,new", [(True, 1), (1, True), (False, 0), (0, False)])
def test_equal_literal_values_of_different_types_are_changes(old: object, new: object) -> None:
    current = from_mapping(ChoiceSettings, {"live": old, "fixed": old})
    proposed = from_mapping(ChoiceSettings, {"live": new, "fixed": new})

    updated, result = apply_live(current, proposed)

    assert type(updated.live) is type(new)
    assert updated.live == new
    assert type(updated.fixed) is type(old)
    assert updated.fixed == old
    assert result.applied == ("live",)
    assert result.restart_required == ("fixed",)


@pytest.mark.parametrize("value", [True, 1, False, 0, 2, "auto"])
def test_identical_literal_values_are_unchanged(value: object) -> None:
    current = from_mapping(ChoiceSettings, {"live": value, "fixed": value})

    updated, result = apply_live(
        current, from_mapping(ChoiceSettings, {"live": value, "fixed": value})
    )

    assert updated is current
    assert result.applied == ()
    assert result.restart_required == ()


@pytest.mark.parametrize("old,new", [(1, 2), (True, False), ("auto", 2)])
def test_unequal_literal_values_remain_changes(old: object, new: object) -> None:
    current = from_mapping(ChoiceSettings, {"live": old, "fixed": old})
    proposed = from_mapping(ChoiceSettings, {"live": new, "fixed": new})

    updated, result = apply_live(current, proposed)

    assert type(updated.live) is type(new)
    assert updated.live == new
    assert type(updated.fixed) is type(old)
    assert updated.fixed == old
    assert result.applied == ("live",)
    assert result.restart_required == ("fixed",)


@section
class OptionalGroup:
    policy: UpdateValues | None = setting(default=None, help="Optional policy.")


@section
class OptionalSettings:
    live: UpdateValues | None = setting(default=None, help="Optional live group.")
    fixed: UpdateValues | None = setting(
        default=None, help="Optional restart group.", restart=True
    )
    nested: OptionalGroup = setting(
        default=OptionalGroup(), help="A restart parent.", restart=True
    )
    other: int = setting(default=1, help="An unrelated value.")


@pytest.mark.parametrize("present", [False, True])
def test_unchanged_optional_groups_compare_without_missing_paths(present: bool) -> None:
    policy = UpdateValues() if present else None
    current = OptionalSettings(live=policy, fixed=policy, nested=OptionalGroup(policy=policy))
    proposed = OptionalSettings(live=policy, fixed=policy, nested=OptionalGroup(policy=policy))

    updated, result = apply_live(current, proposed)

    assert updated is current
    assert result.applied == ()
    assert result.restart_required == ()


@pytest.mark.parametrize("adding", [False, True])
def test_optional_group_presence_changes_use_group_paths_and_restart_policy(adding: bool) -> None:
    policy = UpdateValues(live=2, fixed=2)
    old = None if adding else policy
    new = policy if adding else None
    current = OptionalSettings(live=old, fixed=old, nested=OptionalGroup(policy=old))
    proposed = OptionalSettings(live=new, fixed=new, nested=OptionalGroup(policy=new), other=2)

    updated, result = apply_live(current, proposed)

    assert updated.live == new
    assert updated.fixed == old
    assert updated.nested.policy == old
    assert updated.other == 2
    assert result.applied == ("live", "other")
    assert result.restart_required == ("fixed", "nested.policy")
    assert current.other == 1
    assert proposed.fixed == new


def test_present_optional_groups_compare_their_children() -> None:
    current = OptionalSettings(live=UpdateValues(), fixed=UpdateValues())
    proposed = OptionalSettings(
        live=UpdateValues(live=2, fixed=2), fixed=UpdateValues(live=2, fixed=2)
    )

    updated, result = apply_live(current, proposed)

    assert updated.live == UpdateValues(live=2)
    assert updated.fixed == current.fixed
    assert result.applied == ("live.live",)
    assert result.restart_required == ("live.fixed", "fixed.live", "fixed.fixed")
