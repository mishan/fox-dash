from datetime import date, timedelta
from itertools import permutations
from pathlib import Path

import pytest

from fox_dash.art import BUNDLED, Art
from fox_dash.config import ArtConfig, ConfigError, load
from tests.test_config import GOOD, write

LEAP_YEAR = [date(2028, 1, 1) + timedelta(days=i) for i in range(366)]
DEFAULT = "plain"
PACK = f'default = "{DEFAULT}.svg"'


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
    assert art(tmp_path, pack, own).scene(date.fromisoformat(day)).svg == drawing(shown)


def test_default_is_shown_while_the_date_is_not_known(tmp_path: Path) -> None:
    every_day = art(tmp_path, entry("a", "01-01", "12-31"))
    assert {every_day.scene(day).svg for day in LEAP_YEAR} == {drawing("a")}
    assert every_day.scene(None).svg == drawing(DEFAULT)


def test_own_scene_brings_its_title(tmp_path: Path) -> None:
    own = entry("own", "05-03", "05-03", "art.scene") + 'title = "Party"\n'
    shown = art(tmp_path, "", own)
    assert shown.scene(date(2026, 5, 3)).title == "Party"
    assert shown.scene(date(2026, 5, 4)).title is None


@pytest.mark.parametrize(
    ("pack", "own", "named"),
    [
        (entry("a", "05-01", "05-03") + entry("b", "05-03", "05-05"), "", "a.svg and b.svg in .*"),
        (entry("a", "02-30", "03-01"), "", "pack.toml .*\n.*scene.0.from: .*like 12-31"),
        ("", entry("own", "May 3", "05-03", "art.scene"), "config.toml .*\n.*art.scene.0.from"),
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
        assert art(tmp_path, "".join(scenes)).scene(date(2026, 5, 3)).svg == drawing("c")


def test_pack_beside_the_config_beats_a_bundled_one(tmp_path: Path) -> None:
    art(tmp_path, "")
    (tmp_path / "pack").rename(tmp_path / "fox")
    ours = Art(tmp_path, ArtConfig(pack="fox"))
    assert ours.scene(None).svg == drawing(DEFAULT)


def test_missing_pack_is_named(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r'art\.pack: no pack called "nowhere"'):
        Art(tmp_path, ArtConfig(pack="nowhere"))


@pytest.mark.parametrize("name", sorted(folder.name for folder in BUNDLED.iterdir()))
def test_every_drawing_in_a_bundled_pack_has_its_day(tmp_path: Path, name: str) -> None:
    pack = Art(tmp_path, ArtConfig(pack=name))
    shown = {pack.scene(day).svg for day in (None, *LEAP_YEAR)}
    assert shown == {file.read_text() for file in (BUNDLED / name).glob("*.svg")}
