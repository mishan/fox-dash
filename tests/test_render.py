import io
from dataclasses import fields, replace
from datetime import date, time
from pathlib import Path
from typing import Any, get_args

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image, ImageChops

from fox_dash import demo
from fox_dash.art import BUNDLED, Art, Scene
from fox_dash.config import ArtConfig
from fox_dash.render import chart_points, render
from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile, TileIcon, Weather

SCENE_BOX = (230, 16, 554, 336)
GROUND_LINE = 334
NO_SCENE = Scene('<svg xmlns="http://www.w3.org/2000/svg"/>')
ART = Art(Path(), ArtConfig())


def draw(snapshot: Snapshot = demo.SNAPSHOT, scene: Scene = NO_SCENE) -> Image.Image:
    return Image.open(io.BytesIO(render(snapshot, demo.UPDATED, scene)))


def changed_area(a: Image.Image, b: Image.Image) -> tuple[int, int, int, int] | None:
    return ImageChops.difference(a.convert("L"), b.convert("L")).getbbox()


def test_readme_shows_what_the_demo_draws() -> None:
    committed = Image.open(Path("docs/dashboard.png"))
    assert changed_area(committed, draw(scene=ART.scene(demo.SNAPSHOT, demo.UPDATED))) is None


def test_picture_is_what_the_panel_takes() -> None:
    picture = draw()
    assert (picture.format, picture.mode, picture.size) == ("PNG", "1", (800, 480))


CHANGES: dict[str, Any] = {
    "title": "Other",
    "today": date(2026, 12, 30),
    "inside": None,
    "humidity": None,
    "co2": Co2(650, estimated=True),
    "history": (66.0, 72.0, 69.7),
    "outside": None,
    "weather": "snow",
    "weather_text": "Snow",
    "forecast": (),
    "tiles": (),
    "battery_quarters": None,
}


@pytest.mark.parametrize("field", [f.name for f in fields(Snapshot)])
def test_every_change_to_the_snapshot_shows(field: str) -> None:
    changed = replace(demo.SNAPSHOT, **{field: CHANGES[field]})
    assert changed_area(draw(), draw(changed)) is not None


def test_every_icon_is_its_own_drawing() -> None:
    def weather(icon: Weather) -> bytes:
        return draw(Snapshot("", demo.SNAPSHOT.today, weather=icon)).tobytes()

    def tile(icon: TileIcon, on: bool) -> bytes:
        return draw(Snapshot("", demo.SNAPSHOT.today, tiles=(Tile("", "", icon, on),))).tobytes()

    no_such: Any = "no such icon"
    weathers = [*get_args(Weather.__value__), no_such]
    assert len({weather(icon) for icon in weathers}) == len(weathers)
    for on in (False, True):
        icons = [*get_args(TileIcon.__value__), no_such]
        assert len({tile(icon, on) for icon in icons}) == len(icons)


def test_scene_changes_nothing_outside_its_box() -> None:
    flood = Scene("""<?xml version="1.0"?>
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="230 16 324 320">
        <style>text { fill: #fff } path { stroke-width: 9 }</style>
        <defs><path id="cloud" d="M0 0 h9"/></defs>
        <rect x="-999" y="-999" width="9999" height="9999"/></svg>""")
    assert changed_area(draw(), draw(scene=flood)) == (*SCENE_BOX[:3], GROUND_LINE)


@pytest.mark.parametrize("name", sorted(file.stem for file in (BUNDLED / "fox").glob("*.svg")))
def test_scene_is_drawn_in_black_and_white(name: str) -> None:
    before, after = (
        draw().crop(SCENE_BOX),
        draw(scene=Scene((BUNDLED / "fox" / f"{name}.svg").read_text())).crop(SCENE_BOX),
    )
    assert changed_area(before, after) is not None
    assert after.convert("L").getextrema() == (0, 255)


def test_title_of_a_scene_stands_in_for_the_usual_one() -> None:
    ours = draw(replace(demo.SNAPSHOT, title="Party"))
    theirs = draw(scene=replace(NO_SCENE, title="Party"))
    assert changed_area(draw(), theirs) is not None
    assert changed_area(ours, theirs) is None


def with_text(field: str, text: str) -> Snapshot:
    change: dict[str, Any] = {field: text}
    if field in ("title", "weather_text"):
        return replace(demo.SNAPSHOT, **change)
    if field == "forecast":
        return replace(demo.SNAPSHOT, forecast=(Forecast(text, "sun", 49),))
    tile = replace(Tile("", "", "plug"), **change)
    return replace(demo.SNAPSHOT, tiles=(tile, *demo.SNAPSHOT.tiles[1:]))


@pytest.mark.parametrize("text", ["W" * 200, "i" * 200, "Ceiling lamp over the desk by the door"])
@pytest.mark.parametrize(
    ("field", "left", "right"),
    [
        ("title", 24, 248),
        ("weather_text", 560, 776),
        ("forecast", 547, 625),
        ("name", 40, 158),
        ("state", 40, 158),
    ],
)
def test_long_text_stays_in_its_space(field: str, left: int, right: int, text: str) -> None:
    area = changed_area(draw(with_text(field, "")), draw(with_text(field, text)))
    assert area is not None
    assert left <= area[0] < area[2] <= right


def test_long_title_of_a_scene_stays_off_the_fox_and_the_date() -> None:
    long = replace(NO_SCENE, title="W" * 60)
    area = changed_area(draw(replace(demo.SNAPSHOT, title="")), draw(scene=long))
    assert area is not None
    assert 24 <= area[0] < area[2] <= 350


def test_large_co2_reading_stays_off_the_fox() -> None:
    area = changed_area(
        draw(replace(demo.SNAPSHOT, co2=None)),
        draw(replace(demo.SNAPSHOT, co2=Co2(40000, estimated=True))),
    )
    assert area is not None
    assert area[2] <= 302


def test_characters_the_font_lacks_are_left_out() -> None:
    fox, plain = (draw(with_text("name", name)) for name in ("\U0001f98a Lamp \u706f", "Lamp"))
    assert changed_area(fox, plain) is None


def test_device_that_is_not_answering_looks_neither_on_nor_off() -> None:
    on, off, unknown = (
        draw(replace(demo.SNAPSHOT, tiles=(Tile("Lamp", "--", "lamp", state),))).tobytes()
        for state in (True, False, None)
    )
    assert len({on, off, unknown}) == 3


def test_old_picture_says_so() -> None:
    fresh, stale = (
        Image.open(io.BytesIO(render(demo.SNAPSHOT, demo.UPDATED, NO_SCENE, stale=stale)))
        for stale in (False, True)
    )
    area = changed_area(fresh, stale)
    assert area is not None
    assert 486 <= area[0] < area[2] <= 734
    assert 38 <= area[1] < area[3] <= 61
    white = stale.crop(area).convert("L").histogram()[255]
    assert white < (area[2] - area[0]) * (area[3] - area[1]) / 2


def test_steady_room_draws_a_nearly_level_line() -> None:
    line = [y for _, y in chart_points((70.0, 70.1, 70.0, 70.1))]
    assert 0 < max(line) - min(line) < 3
    swing = [y for _, y in chart_points((60.0, 80.0))]
    assert swing == [292, 248]


words = st.text(max_size=60)
degrees = st.none() | st.integers(-99, 199)
weathers: st.SearchStrategy[Weather] = st.sampled_from(get_args(Weather.__value__))
icons: st.SearchStrategy[TileIcon] = st.sampled_from(get_args(TileIcon.__value__))
snapshots = st.builds(
    Snapshot,
    title=words,
    today=st.dates(),
    inside=degrees,
    humidity=st.none() | st.integers(0, 100),
    co2=st.none() | st.builds(Co2, st.integers(0, 99999), st.booleans()),
    history=st.lists(st.floats(-99, 199), max_size=30).map(tuple),
    outside=degrees,
    weather=weathers,
    weather_text=words,
    forecast=st.lists(st.builds(Forecast, words, weathers, degrees), max_size=3).map(tuple),
    tiles=st.lists(st.builds(Tile, words, words, icons, st.none() | st.booleans()), max_size=5).map(
        tuple
    ),
    battery_quarters=st.none() | st.integers(0, 4),
)


@settings(max_examples=50, deadline=None)
@given(snapshots, st.times())
def test_any_snapshot_can_be_drawn(snapshot: Snapshot, updated: time) -> None:
    picture = Image.open(io.BytesIO(render(snapshot, updated, NO_SCENE)))
    assert picture.size == (800, 480)
    assert picture.convert("L").getextrema() == (0, 255)
