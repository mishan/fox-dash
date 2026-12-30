import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from hypothesis import given, settings
from hypothesis import strategies as st

from fox_dash import ha
from fox_dash.config import Config, TileConfig, load
from fox_dash.ha import HomeAssistant, HomeAssistantError, TokenRefusedError
from fox_dash.render import render
from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile
from fox_dash.source import CONDITIONS, Hour, Source, settle, tile, weather_text
from tests.conftest import ALLOWED, NOW, TOKEN, FakeHomeAssistant

EXPECTED = Snapshot(
    title="Fox Den",
    today=date(2026, 12, 29),
    inside=70,
    humidity=41,
    co2=Co2(650),
    history=(66.0,) * 36 + (72.0,) * 12 + (70,),
    outside=46,
    weather="rain",
    weather_text="Rain until 3 PM",
    forecast=(
        Forecast("Noon", "rain", 45),
        Forecast("4 PM", "cloud", 49),
        Forecast("8 PM", "cloud", 53),
    ),
    tiles=(Tile("Lamp", "On, 60%", "lamp", True), Tile("Blinds", "Open", "blinds")),
)


@pytest.fixture
async def source(config_file: Path) -> AsyncIterator[Source]:
    config, token = load(config_file)
    async with aiohttp.ClientSession() as session:
        yield Source(config, HomeAssistant(session, str(config.home_assistant.url), token))


async def test_reads_the_room(source: Source, fake_ha: FakeHomeAssistant) -> None:
    assert await source.read(NOW) == EXPECTED
    assert fake_ha.seen == set(ALLOWED)


@pytest.mark.parametrize(
    ("states", "change"),
    [
        ({"sensor.co2": {"state": "unavailable"}}, {"co2": Co2(900, estimated=True)}),
        ({"sensor.co2": None, "sensor.eco2": {"state": "nan"}}, {"co2": None}),
        ({"sensor.garden": {"state": "unknown"}}, {"outside": 48}),
        ({"sensor.humidity": {"state": "4130"}}, {"humidity": None}),
        ({"weather.home": None}, {"weather": "unknown", "weather_text": ""}),
        ({"light.lamp": None}, {"tiles": (Tile("Lamp", "--", "lamp", None), EXPECTED.tiles[1])}),
    ],
)
async def test_missing_reading_affects_only_itself(
    source: Source, fake_ha: FakeHomeAssistant, states: dict[str, Any], change: dict[str, Any]
) -> None:
    fake_ha.states |= states
    assert await source.read(NOW) == replace(EXPECTED, **change)


async def slow(request: web.Request) -> web.StreamResponse:
    await asyncio.sleep(1)
    return web.Response()


async def hang_up(request: web.Request) -> web.StreamResponse:
    assert request.transport is not None
    request.transport.close()
    return web.Response()


def answer(**kwargs: Any) -> Callable[[web.Request], Awaitable[web.StreamResponse]]:
    async def respond(request: web.Request) -> web.StreamResponse:
        return web.Response(**kwargs)

    return respond


FAILURES = {
    "error": answer(status=500, text=TOKEN),
    "refused": answer(status=401),
    "not json": answer(text="<html>"),
    "broken json": answer(text="{", content_type="application/json"),
    "redirect": answer(status=302, headers={"Location": "/elsewhere"}),
    "slow": slow,
    "hang up": hang_up,
}


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("kind", ALLOWED)
async def test_any_failure_is_reported_and_recovered_from(
    source: Source,
    fake_ha: FakeHomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
    failure: str,
) -> None:
    monkeypatch.setattr(ha, "TIMEOUT", aiohttp.ClientTimeout(total=0.2))
    caplog.set_level(logging.DEBUG)
    fake_ha.broken[kind] = FAILURES[failure]
    if kind in ("config", "state"):
        error = TokenRefusedError if failure == "refused" else HomeAssistantError
        with pytest.raises(error) as raised:
            await source.read(NOW)
        assert TOKEN not in str(raised.value)
    else:
        partial = await source.read(NOW)
        assert (partial.inside, partial.tiles) == (70, EXPECTED.tiles)
        assert "no history or forecast" in caplog.text
    assert kind in fake_ha.seen
    assert TOKEN not in caplog.text

    fake_ha.broken.clear()
    later = await source.read(NOW + timedelta(minutes=11))
    assert (later.forecast, later.tiles) == (EXPECTED.forecast, EXPECTED.tiles)
    assert len(later.history) > 40


async def test_history_is_dropped_once_it_is_too_old_to_be_the_last_day(
    source: Source, fake_ha: FakeHomeAssistant
) -> None:
    await source.read(NOW)
    fake_ha.broken["history"] = FAILURES["error"]
    assert len((await source.read(NOW + timedelta(minutes=30))).history) > 40
    assert (await source.read(NOW + timedelta(hours=2))).history == (70,)


async def test_command_draws_the_room(config_file: Path, fake_ha: FakeHomeAssistant) -> None:
    async def draw() -> tuple[int | None, str]:
        command = Path(sys.executable).with_name("fox-dash")
        process = await asyncio.create_subprocess_exec(
            command, "draw", config_file, picture, stdout=-1, stderr=asyncio.subprocess.STDOUT
        )
        output, _ = await process.communicate()
        return process.returncode, output.decode()

    picture = config_file.with_name("picture.png")
    assert await draw() == (0, "")
    assert picture.read_bytes().startswith(b"\x89PNG")

    fake_ha.broken["state"] = FAILURES["refused"]
    assert await draw() == (1, "fox-dash: Home Assistant refused the token\n")


@given(st.lists(st.none() | st.floats(0, 3000), min_size=1, max_size=30))
def test_shown_value_stays_near_the_reading_and_ignores_noise(readings: list[float | None]) -> None:
    shown = None
    for reading in readings:
        before, shown = shown, settle(shown, reading, gap=40, step=50)
        assert (shown is None) == (reading is None)
        if reading is not None and shown is not None:
            assert abs(shown - reading) < 40
            if before is not None and abs(before - reading) < 40:
                assert shown == before


@pytest.mark.parametrize(
    ("entity", "state", "attributes", "text", "on"),
    [
        ("light.a", "on", {"brightness": 1}, "On, 1%", True),
        ("light.a", "on", {"brightness": None}, "On", True),
        ("light.a", "off", {"brightness": 200}, "Off", False),
        ("switch.a", "on", {}, "On", True),
        ("fan.a", "on", {"percentage": 33}, "On, 33%", True),
        ("binary_sensor.a", "on", {"device_class": "window"}, "Open", True),
        ("binary_sensor.a", "off", {"device_class": "window"}, "Closed", False),
        ("binary_sensor.a", "on", {"device_class": "occupancy"}, "On", True),
        ("cover.a", "closing", {}, "Closing", False),
        ("light.a", "unavailable", {}, "--", None),
        ("cover.a", "on", {}, "--", None),
    ],
)
def test_tile_state(
    entity: str, state: str, attributes: dict[str, Any], text: str, on: bool | None
) -> None:
    config = TileConfig(entity=entity, name="A", icon="plug")
    assert tile(config, {"state": state, "attributes": attributes}) == Tile("A", text, "plug", on)


@pytest.mark.parametrize(
    ("now", "ahead", "text"),
    [
        ("rainy", ["rainy", "cloudy"], "Rain until Noon"),
        ("rainy", ["rainy"] * 14, "Rain"),
        ("cloudy", ["cloudy", "cloudy", "snowy"], "Snow at 1 PM"),
        ("sunny", ["sunny"] * 13 + ["rainy"], "Sunny"),
        ("clear-night", [], "Clear"),
    ],
)
def test_weather_words(now: str, ahead: list[str], text: str) -> None:
    start = datetime(2026, 12, 29, 10, 30)
    times = [start.replace(minute=0) + timedelta(hours=i + 1) for i in range(len(ahead))]
    hours = [Hour(time, condition, None) for time, condition in zip(times, ahead, strict=True)]
    assert weather_text(now, hours, start) == text


junk = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats()
    | st.text(max_size=5)
    | st.sampled_from(["on", "open", "70", "1e999", NOW.isoformat(), *CONDITIONS]),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(
            st.sampled_from(
                [
                    "state",
                    "attributes",
                    "brightness",
                    "temperature",
                    "last_changed",
                    "datetime",
                    "condition",
                    "device_class",
                    "forecast",
                    "service_response",
                    "weather.home",
                ]
            ),
            inner,
            max_size=5,
        )
    ),
    max_leaves=12,
)
records = st.lists(st.fixed_dictionaries({"last_changed": junk, "state": junk}), max_size=3)
rows = st.lists(
    st.fixed_dictionaries({"datetime": junk, "condition": junk, "temperature": junk}), max_size=3
)


class Answers(HomeAssistant):
    """The parsed answers, straight to the source: the HTTP side is tested above."""

    def __init__(self, states: Any, history: Any, forecast: Any) -> None:
        self.answers = states, history, forecast

    async def time_zone(self) -> str:
        return "America/Los_Angeles"

    async def state(self, entity: str) -> Any:
        return self.answers[0].get(entity)

    async def history(self, entity: str, start: datetime) -> Any:
        return self.answers[1]

    async def hourly_forecast(self, entity: str) -> Any:
        return self.answers[2]


ENTITIES = ["sensor.room", "sensor.humidity", "sensor.co2", "weather.home", "light.lamp"]


@settings(max_examples=200, deadline=None)
@given(
    states=st.dictionaries(
        st.sampled_from(ENTITIES), junk | st.fixed_dictionaries({"state": junk})
    ),
    history=junk | records.map(lambda r: [r]),
    forecast=junk | rows.map(lambda r: {"service_response": {"weather.home": {"forecast": r}}}),
)
def test_junk_never_stops_the_picture(states: Any, history: Any, forecast: Any) -> None:
    config = Config.model_validate(
        {
            "title": "Fox Den",
            "home_assistant": {"url": "http://ha.example", "token_file": "token"},
            "room": {
                "temperature": ["sensor.room"],
                "humidity": ["sensor.humidity"],
                "co2": ["sensor.co2"],
            },
            "outside": {"weather": "weather.home"},
            "tile": [{"entity": "light.lamp", "name": "Lamp", "icon": "lamp"}],
        }
    )
    snapshot = asyncio.run(Source(config, Answers(states, history, forecast)).read(NOW))
    json.dumps([snapshot.history, snapshot.inside], allow_nan=False)
    assert render(snapshot, NOW.time(), '<svg xmlns="http://www.w3.org/2000/svg"/>')
