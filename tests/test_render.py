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
from fox_dash.render import _font, fit, render, scene
from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile, TileIcon, Weather

SCENE_BOX = (230, 16, 554, 336)
GROUND_LINE = 334
NO_SCENE = '<svg xmlns="http://www.w3.org/2000/svg"/>'


def draw(snapshot: Snapshot = demo.SNAPSHOT, scene_svg: str = NO_SCENE) -> Image.Image:
    return Image.open(io.BytesIO(render(snapshot, demo.UPDATED, scene_svg)))


def changed_area(a: Image.Image, b: Image.Image) -> tuple[int, int, int, int] | None:
    return ImageChops.difference(a.convert("L"), b.convert("L")).getbbox()


def test_readme_shows_what_the_demo_draws() -> None:
    committed = Image.open(Path("docs/dashboard.png"))
    assert changed_area(committed, draw(scene_svg=scene("plain"))) is None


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


def test_scene_stays_in_its_box() -> None:
    flood = '<svg xmlns="http://www.w3.org/2000/svg"><rect x="-999" y="-999" width="9999" height="9999"/></svg>'
    assert changed_area(draw(), draw(scene_svg=flood)) == (*SCENE_BOX[:3], GROUND_LINE)


@pytest.mark.parametrize("name", ["plain"])
def test_scene_is_drawn_in_black_and_white(name: str) -> None:
    before, after = draw().crop(SCENE_BOX), draw(scene_svg=scene(name)).crop(SCENE_BOX)
    assert changed_area(before, after) is not None
    assert after.convert("L").getextrema() == (0, 255)


def test_long_tile_text_stays_in_its_tile() -> None:
    def tiles(text: str) -> Image.Image:
        return draw(replace(demo.SNAPSHOT, tiles=(Tile(text, text, "plug"), Tile("", "", "plug"))))

    left, _, right, _ = changed_area(tiles(""), tiles("W" * 200)) or pytest.fail("nothing drawn")
    assert left >= 26 + 14
    assert right <= 26 + 368 - 10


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
    tiles=st.lists(st.builds(Tile, words, words, icons, st.booleans()), max_size=5).map(tuple),
    battery_quarters=st.none() | st.integers(0, 4),
)


@settings(max_examples=50, deadline=None)
@given(snapshots, st.times())
def test_any_snapshot_can_be_drawn(snapshot: Snapshot, updated: time) -> None:
    picture = Image.open(io.BytesIO(render(snapshot, updated, NO_SCENE)))
    assert picture.size == (800, 480)
    assert picture.convert("L").getextrema() == (0, 255)


@settings(deadline=None)
@given(words, st.integers(14, 84), st.integers(60, 300))
def test_fitted_text_is_never_wider_than_its_space(text: str, size: int, width: int) -> None:
    fitted, new_size = fit(text, size, width)
    assert _font(new_size, 500).getlength(fitted) <= width
