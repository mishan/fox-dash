from datetime import date, time, timedelta
from itertools import permutations, product
from pathlib import Path
from typing import get_args

import pytest

from fox_dash.art import BUNDLED, Art, Scene
from fox_dash.config import ArtConfig, ConfigError, load
from fox_dash.snapshot import Snapshot, Weather
from tests.test_config import GOOD, write

LEAP_YEAR = [date(2028, 1, 1) + timedelta(days=i) for i in range(366)]
DEFAULT = "plain"
PACK = f'default = "{DEFAULT}.svg"'


NOON = time(12)


def on(shown: Art, day: date) -> Scene:
    return shown.scene(Snapshot("", day), NOON)


def drawing(name: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg"><title>{name}</title></svg>'


def entry(name: str, first: str, last: str, table: str = "scene") -> str:
    return f'\n[[{table}]]\nfile = "{name}.svg"\nfrom = "{first}"\nto = "{last}"\n'


def art(folder: Path, pack: str, own: str = "") -> Art:
    pack_folder = folder / "pack"
    pack_folder.mkdir(exist_ok=True)
    (pack_folder / "pack.toml").write_text(PACK + pack)
    for name in (DEFAULT, "a", "b"):
        (pack_folder / f"{name}.svg").write_text(drawing(name))
    (folder / "own.svg").write_text(drawing("own"))
    config, _ = load(write(folder, f'{GOOD}\n[art]\npack = "pack"\n{own}'))
    return Art(folder, config.art)


@pytest.mark.parametrize(
    ("pack", "own", "day", "shown"),
    [
        ("", "", "2026-05-01", DEFAULT),
        (entry("a", "05-01", "05-03"), "", "2026-04-30", DEFAULT),
        (entry("a", "05-01", "05-03"), "", "2026-05-01", "a"),
        (entry("a", "05-01", "05-03"), "", "2026-05-03", "a"),
        (entry("a", "05-01", "05-03"), "", "2026-05-04", DEFAULT),
        (entry("a", "12-21", "03-19"), "", "2026-12-31", "a"),
        (entry("a", "12-21", "03-19"), "", "2027-01-01", "a"),
        (entry("a", "12-21", "03-19"), "", "2027-06-01", DEFAULT),
        (entry("a", "03-01", "03-01"), "", "2027-03-01", "a"),
        (entry("a", "03-01", "03-01"), "", "2028-03-01", "a"),
        (entry("a", "03-01", "03-01"), "", "2028-02-29", DEFAULT),
        (entry("a", "02-28", "03-01"), "", "2028-02-29", "a"),
        (entry("a", "05-01", "05-09") + entry("b", "05-03", "05-04"), "", "2026-05-03", "b"),
        (entry("b", "05-03", "05-04") + entry("a", "05-01", "05-09"), "", "2026-05-03", "b"),
        (entry("a", "05-03", "05-03"), entry("own", "05-01", "05-09", "art.scene"),
         "2026-05-03", "own"),
        (entry("a", "05-03", "05-03"), entry("own", "05-03", "05-03", "art.scene"),
         "2026-05-03", "own"),
    ],
)  # fmt: skip
def test_scene_of_a_day(tmp_path: Path, pack: str, own: str, day: str, shown: str) -> None:
    assert on(art(tmp_path, pack, own), date.fromisoformat(day)).svg == drawing(shown)


def test_default_is_shown_while_the_date_is_not_known(tmp_path: Path) -> None:
    every_day = art(tmp_path, entry("a", "01-01", "12-31"))
    assert {on(every_day, day).svg for day in LEAP_YEAR} == {drawing("a")}
    assert every_day.scene(None, NOON).svg == drawing(DEFAULT)


def test_own_scene_brings_its_title(tmp_path: Path) -> None:
    own = entry("own", "05-03", "05-03", "art.scene") + 'title = "Party"\n'
    shown = art(tmp_path, "", own)
    assert on(shown, date(2026, 5, 3)).title == "Party"
    assert on(shown, date(2026, 5, 4)).title is None


@pytest.mark.parametrize(
    ("pack", "own", "named"),
    [
        (entry("a", "05-01", "05-03") + entry("b", "05-03", "05-05"), "", "a.svg and b.svg in .*"),
        (entry("a", "02-30", "03-01"), "", "pack.toml .*\n.*scene.0.from: .*like 12-31"),
        ("", entry("own", "May 3", "05-03", "art.scene"), "config.toml .*\n.*art.scene.0.from"),
        ('\n[[mood]]\nfile = "a.svg"\nwhen = ["rainy"]\n', "", "pack.toml .*\n.*mood.0.when"),
        ("", '[art.hours]\nday = "9 AM"\n', 'art.hours.day: .*like "21:30"'),
        ("", '[art.hours]\nbedtime = "08:00"\n', "art.hours: .*morning, day, bedtime, asleep"),
        ("", entry("gone", "05-03", "05-03", "art.scene"), "can't read .*gone.svg"),
        ("", entry("token", "05-03", "05-03", "art.scene").replace(".svg", ""), "isn't a drawing"),
    ],
)
def test_mistake_is_named(tmp_path: Path, pack: str, own: str, named: str) -> None:
    art(tmp_path, "")
    with pytest.raises(ConfigError, match=named):
        art(tmp_path, pack, own)


def test_shortest_scene_settles_a_tie_in_any_order(tmp_path: Path) -> None:
    a, b = entry("a", "05-01", "05-03"), entry("b", "05-03", "05-05")
    (tmp_path / "pack").mkdir()
    (tmp_path / "pack" / "c.svg").write_text(drawing("c"))
    for scenes in permutations((a, b, entry("c", "05-03", "05-03"))):
        assert on(art(tmp_path, "".join(scenes)), date(2026, 5, 3)).svg == drawing("c")


def test_pack_beside_the_config_beats_a_bundled_one(tmp_path: Path) -> None:
    art(tmp_path, "")
    (tmp_path / "pack").rename(tmp_path / "fox")
    ours = Art(tmp_path, ArtConfig(pack="fox"))
    assert ours.scene(None, NOON).svg == drawing(DEFAULT)


def test_missing_pack_is_named(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r'art\.pack: no pack called "nowhere"'):
        Art(tmp_path, ArtConfig(pack="nowhere"))


MOODS = """
[[mood]]
file = "a.svg"
when = ["asleep", "hot"]
[[mood]]
file = "b.svg"
when = ["rain", "bedtime"]
"""


@pytest.mark.parametrize(
    ("at", "weather", "outside", "shown"),
    [
        ("12:00", "cloud", 60, DEFAULT),
        ("12:00", "rain", 60, "b"),
        ("20:59", "cloud", 60, DEFAULT),
        ("21:00", "cloud", 60, "b"),
        ("00:29", "cloud", 60, "b"),
        ("00:30", "rain", 60, "a"),
        ("05:59", "cloud", 60, "a"),
        ("06:00", "cloud", 60, DEFAULT),
        ("12:00", "sun", 84, DEFAULT),
        ("12:00", "sun", 85, "a"),
        ("12:00", "sun", None, DEFAULT),
        ("20:00", "moon", 85, DEFAULT),
    ],
)
def test_first_mood_that_fits_is_shown(
    tmp_path: Path, at: str, weather: Weather, outside: int | None, shown: str
) -> None:
    settings = 'hot = 85\n[art.hours]\nasleep = "00:30"\n'
    snapshot = Snapshot("", LEAP_YEAR[0], weather=weather, outside=outside)
    scene = art(tmp_path, MOODS, settings).scene(snapshot, time.fromisoformat(at))
    assert scene.svg == drawing(shown)


@pytest.mark.parametrize(
    ("pack", "own", "shown"),
    [
        (entry("a", "05-03", "05-03"), "", "b"),
        (entry("a", "05-03", "05-03") + "all_day = true\n", "", "a"),
        ("", entry("own", "05-03", "05-03", "art.scene"), "own"),
        ("", entry("own", "05-03", "05-03", "art.scene") + "all_day = false\n", "b"),
    ],
)
def test_special_day_keeps_its_scene(tmp_path: Path, pack: str, own: str, shown: str) -> None:
    rain = Snapshot("", date(2026, 5, 3), weather="rain")
    assert art(tmp_path, MOODS + pack, own).scene(rain, NOON).svg == drawing(shown)


@pytest.mark.parametrize("name", sorted(folder.name for folder in BUNDLED.iterdir()))
def test_every_drawing_in_a_bundled_pack_has_its_moment(tmp_path: Path, name: str) -> None:
    pack = Art(tmp_path, ArtConfig(pack=name, hot=85))
    moments = product(LEAP_YEAR[::4], range(24), get_args(Weather.__value__), (60, 90))
    shown = {
        pack.scene(Snapshot("", day, weather=weather, outside=outside), time(hour)).svg
        for day, hour, weather, outside in moments
    } | {pack.scene(None, NOON).svg}
    assert shown == {file.read_text() for file in (BUNDLED / name).glob("*.svg")}
