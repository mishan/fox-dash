from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from fox_dash import demo
from fox_dash.art import Scene
from fox_dash.cadence import Cadence, quarters
from fox_dash.config import Kit
from fox_dash.panel import Panel
from fox_dash.snapshot import Snapshot
from tests.conftest import NOW

NO_SCENE = Scene('<svg xmlns="http://www.w3.org/2000/svg"/>')

steps = st.lists(
    st.tuples(
        st.sampled_from(["same", "changed", "no answer", "covered", "battery"]),
        st.integers(0, 40),  # minutes since the last step
    ),
    max_size=8,
)


@settings(max_examples=40, deadline=None)
@example([("battery", 0), ("same", 1), ("same", 1)])
@example([("no answer", 60), ("no answer", 1), ("same", 1)])
@given(steps)
def test_new_picture_exactly_when_there_is_something_new(steps: list[tuple[str, int]]) -> None:
    panel = Panel("", lambda *_: NO_SCENE)
    now, room = NOW, demo.SNAPSHOT
    panel.answered(room, now)
    drawn = answered = now
    stale = battery_changed = False
    names = [panel.name]
    for act, minutes in steps:
        now += timedelta(minutes=minutes)
        before, picture = panel.name, panel.picture
        if act == "covered":
            panel.rename()
            assert panel.picture == picture
            expected = True
        elif act == "battery":
            panel.battery_quarters = ((panel.battery_quarters or 0) + 1) % 5
            battery_changed, expected = True, False
        elif act == "no answer":
            panel.unanswered("", now)
            expected = not stale and now - answered >= timedelta(hours=1)
            stale = stale or expected
        else:
            if act == "changed":
                room = replace(room, inside=(room.inside or 0) + 1)
            panel.answered(room, now)
            expected = (
                act == "changed" or stale or battery_changed or now - drawn >= timedelta(minutes=15)
            )
            answered = now
            if expected:
                drawn, stale, battery_changed = now, False, False
        assert (panel.name != before) == expected
        if expected:
            assert panel.name not in names
            names.append(panel.name)


@pytest.mark.parametrize(
    ("power", "volts", "seconds"),
    [
        ("plugged", [3.5], 30),
        ("battery", [4.2], 900),
        ("auto", [], 900),
        ("auto", [4.2], 30),
        ("auto", [4.2, 4.12], 900),  # unplugged: it drops at once
        ("auto", [3.7, 3.72, 3.74], 30),  # charging from low
        ("auto", [4.2, 4.19, 4.2, 4.18], 30),
        ("auto", [4.1, 4.09, 4.1], 900),
        ("auto", [4.2, None], 30),
    ],
)
def test_interval_follows_the_power(power: str, volts: list[float | None], seconds: int) -> None:
    cadence = Cadence(Kit.model_validate({"power": power}))
    for reading in volts:
        cadence.note(reading, None)
    assert cadence.seconds == seconds


def test_kit_that_reports_usb_is_believed() -> None:
    cadence = Cadence(Kit())
    cadence.note(3.5, usb=True)
    assert cadence.seconds == 30
    cadence.note(4.2, usb=False)
    assert cadence.seconds == 900


def test_battery_level_does_not_flicker() -> None:
    shown = None
    levels = [shown := quarters(shown, v) for v in (4.2, 3.99, 4.01, 3.97, 3.99, 3.3)]
    assert levels == [4, 4, 4, 3, 3, 0]


def test_scene_that_changes_with_the_hour_is_drawn_at_once() -> None:
    evening = Scene(NO_SCENE.svg, "Evening")
    panel = Panel("", lambda _, at: evening if at.hour >= 21 else NO_SCENE)
    before = NOW.replace(hour=20, minute=59)
    panel.answered(demo.SNAPSHOT, before)
    name, picture = panel.name, panel.picture
    panel.answered(demo.SNAPSHOT, before + timedelta(minutes=1))
    assert panel.name != name
    assert panel.picture != picture
    name = panel.name
    panel.answered(demo.SNAPSHOT, before + timedelta(minutes=2))
    assert panel.name == name


def test_ages_are_right_when_the_clocks_change() -> None:
    pacific = ZoneInfo("America/Los_Angeles")
    before = datetime(2026, 3, 8, 9, 59, 50, tzinfo=UTC)  # 1:59:50 AM, then 3 AM
    panel = Panel("", lambda *_: NO_SCENE)
    panel.answered(demo.SNAPSHOT, before.astimezone(pacific))
    name = panel.name
    panel.unanswered("", (before + timedelta(seconds=20)).astimezone(pacific))
    panel.answered(demo.SNAPSHOT, (before + timedelta(seconds=30)).astimezone(pacific))
    assert panel.name == name
    panel.unanswered("", (before + timedelta(minutes=61)).astimezone(pacific))
    assert panel.name != name


def test_waiting_picture_gives_way_to_an_empty_room() -> None:
    days: list[date | None] = []

    def scene(snapshot: Snapshot | None, _: time) -> Scene:
        days.append(snapshot.today if snapshot else None)
        return NO_SCENE

    panel = Panel("", scene)
    panel.unanswered("Waiting for Home Assistant", NOW)
    waiting = panel.picture
    panel.answered(Snapshot("", NOW.date()), NOW)
    assert panel.picture != waiting
    assert days == [None, NOW.date()]
