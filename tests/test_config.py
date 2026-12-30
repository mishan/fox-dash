from pathlib import Path
from typing import get_args

import pytest

from fox_dash.config import ConfigError, load
from fox_dash.snapshot import TileIcon
from tests.conftest import CONFIG, TOKEN

GOOD = CONFIG.format(url="http://ha.example:8123")


def write(folder: Path, text: str, token: str = TOKEN) -> Path:
    (folder / "token").write_text(token)
    file = folder / "config.toml"
    file.write_text(text)
    return file


def test_example_loads_and_names_every_icon(tmp_path: Path) -> None:
    text = Path("config.example.toml").read_text()
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "token").write_text(TOKEN)
    config, token = load(write(tmp_path, text))
    assert token.get_secret_value() == TOKEN
    assert [source.estimated for source in config.room.co2] == [False, True]
    assert all(icon in text for icon in get_args(TileIcon.__value__))


@pytest.mark.parametrize(
    ("old", "new", "named"),
    [
        ('title = "Fox Den"', "", "title: Field required"),
        ('title = "Fox Den"', "title = ", "isn't valid TOML"),
        ("humidity =", "humidty =", "room.humidty: isn't a setting"),
        ('["sensor.humidity"]', '"sensor.humidity"', "room.humidity: should be a list"),
        ('"sensor.spare"', '"Room Sensor"', "room.temperature.1: should be an entity ID"),
        ("estimated = true", "estimate = true", "room.co2.1.estimate"),
        ('"weather.home"', '"sensor.weather"', "outside.weather"),
        ('"light.lamp"', '"camera.lamp"', "tile.0.entity"),
        ('icon = "blinds"', 'icon = "curtain"', "tile.1.icon"),
        ("[[tile]]", '[[tile]]\nentity="fan.a"\nname="a"\nicon="fan"\n' * 5 + "[[tile]]", "tile"),
        ('token_file = "token"', 'token_file = "nowhere"', "nowhere"),
        ('"http://ha.example:8123"', '"ha.example"', "home_assistant.url"),
        ("[room]", "[kit]\nmac = 'AA:BB'\n[room]", "kit.mac: .*AA:BB:CC:DD:EE:FF"),
        ("[room]", "[kit]\nplugged_seconds = 5\n[room]", "kit.plugged_seconds"),
    ],
)
def test_mistake_is_named(tmp_path: Path, old: str, new: str, named: str) -> None:
    load(write(tmp_path, GOOD))
    assert old in GOOD
    with pytest.raises(ConfigError, match=named) as error:
        load(write(tmp_path, GOOD.replace(old, new, 1)))
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize("token", ["", " \n", "two\nlines", "caf\u00e9"])
def test_token_file_without_a_token_is_refused(tmp_path: Path, token: str) -> None:
    with pytest.raises(ConfigError, match="doesn't hold a token"):
        load(write(tmp_path, GOOD, token))
