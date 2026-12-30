import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from aiohttp import web
from hypothesis import given, settings
from hypothesis import strategies as st

from fox_dash import ha
from fox_dash.art import Scene
from fox_dash.config import Config, TileConfig, load
from fox_dash.ha import HomeAssistant, HomeAssistantError, TokenRefusedError
from fox_dash.render import render
from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile
from fox_dash.source import CONDITIONS, Hour, Source, settle, tile, weather_text
from tests.conftest import ALLOWED, NOW, TOKEN, FakeHomeAssistant, add_black_scene, has_black_scene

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


@pytest.fixture
async def station(config_file: Path) -> AsyncIterator[Source]:
    text = config_file.read_text()
    config_file.write_text(
        text.replace("[outside]", '[outside]\nprecipitation = ["sensor.falling"]')
    )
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
        assert TOKEN not in repr((raised.value, raised.value.__cause__))
    else:
        partial = await source.read(NOW)
        assert (partial.inside, partial.tiles) == (70, EXPECTED.tiles)
        assert partial.history == ((70,) if kind == "history" else EXPECTED.history)
        assert partial.forecast == (() if kind == "forecast" else EXPECTED.forecast)
        await source.read(NOW + timedelta(seconds=70))
        assert caplog.text.count(f"no {kind}: ") == 1
    assert kind in fake_ha.seen
    assert TOKEN not in caplog.text

    fake_ha.broken.clear()
    if kind == "forecast" and failure == "refused":
        await source.read(NOW + timedelta(hours=1))
        assert fake_ha.count("forecast") == 1
        return
    if kind == "history" and failure == "refused":
        return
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


async def test_dead_sensor_loses_its_history_and_gets_it_back(
    source: Source, fake_ha: FakeHomeAssistant
) -> None:
    await source.read(NOW)
    working = {name: fake_ha.states[name] for name in ("sensor.room", "sensor.spare")}
    fake_ha.states |= {name: {"state": "unavailable"} for name in working}
    assert (await source.read(NOW + timedelta(hours=2))).history == ()
    fake_ha.states |= working
    assert len((await source.read(NOW + timedelta(hours=2, minutes=1))).history) > 40


async def test_small_changes_keep_what_is_shown(source: Source, fake_ha: FakeHomeAssistant) -> None:
    def set_states(room: str, humidity: str, co2: str, garden: str) -> None:
        names = ("sensor.room", "sensor.humidity", "sensor.co2", "sensor.garden")
        readings = (room, humidity, co2, garden)
        fake_ha.states |= {n: {"state": r} for n, r in zip(names, readings, strict=True)}

    await source.read(NOW)
    set_states("70.6", "42.5", "680", "45.6")
    assert await source.read(NOW + timedelta(minutes=1)) == EXPECTED
    set_states("70.8", "43.2", "700", "47")
    moved = await source.read(NOW + timedelta(minutes=9))
    assert (moved.inside, moved.humidity, moved.co2, moved.outside) == (71, 43, Co2(700), 47)
    assert (fake_ha.count("history"), fake_ha.count("forecast")) == (1, 1)
    await source.read(NOW + timedelta(minutes=10))
    assert (fake_ha.count("history"), fake_ha.count("forecast")) == (2, 2)


async def test_revoked_token_is_refused_only_once_a_read(
    source: Source, fake_ha: FakeHomeAssistant
) -> None:
    await source.read(NOW)
    fake_ha.broken = dict.fromkeys(ALLOWED, FAILURES["refused"])
    before = len(fake_ha.requests)
    with pytest.raises(TokenRefusedError):
        await source.read(NOW + timedelta(minutes=11))
    assert len(fake_ha.requests) == before + 1


@pytest.mark.parametrize("now", [NOW, datetime(2026, 11, 1, 20, tzinfo=UTC)])
async def test_history_covers_a_day_even_when_the_clocks_change(
    source: Source, fake_ha: FakeHomeAssistant, now: datetime
) -> None:
    await source.read(now)
    start = (now - timedelta(days=1)).isoformat()
    assert f"GET /api/history/period/{start}" in fake_ha.requests


async def test_half_hour_time_zone_has_a_forecast(
    source: Source, fake_ha: FakeHomeAssistant
) -> None:
    fake_ha.time_zone = "Asia/Kolkata"
    snapshot = await source.read(NOW)
    assert [f.label for f in snapshot.forecast] == ["12:30 AM", "4:30 AM", "8:30 AM"]
    assert snapshot.weather_text == "Rain until 4:30 AM"


@pytest.mark.parametrize("zone", ["Mars/Olympus", "../etc", "", None])
async def test_unknown_time_zone_is_reported(
    source: Source, fake_ha: FakeHomeAssistant, zone: str | None
) -> None:
    fake_ha.time_zone = zone
    with pytest.raises(HomeAssistantError, match="time zone"):
        await source.read(NOW)


async def test_missing_entity_is_reported_once(
    source: Source, fake_ha: FakeHomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    del fake_ha.states["light.lamp"]
    await source.read(NOW)
    await source.read(NOW + timedelta(minutes=1))
    assert caplog.text.count("no entity light.lamp") == 1


async def test_command_draws_the_room(config_file: Path, fake_ha: FakeHomeAssistant) -> None:
    async def draw(picture: Path, day: str = "2026-05-02") -> tuple[int | None, str]:
        command = Path(sys.executable).with_name("fox-dash")
        process = await asyncio.create_subprocess_exec(
            *(command, "draw", "--date", day, config_file, picture),
            stdout=-1,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await process.communicate()
        return process.returncode, output.decode()

    add_black_scene(config_file, "05-03", "05-03")
    picture = config_file.with_name("picture.png")
    assert await draw(picture) == (0, "")
    assert not has_black_scene(picture.read_bytes())
    assert await draw(picture, "2026-05-03") == (0, "")
    assert has_black_scene(picture.read_bytes())

    nowhere = config_file.with_name("nowhere") / "picture.png"
    assert await draw(nowhere) == (
        1,
        f"fox-dash: can't write {nowhere}: No such file or directory\n",
    )
    fake_ha.broken["config"] = FAILURES["refused"]
    assert await draw(picture) == (1, "fox-dash: Home Assistant refused the token\n")
    fake_ha.broken["config"] = FAILURES["not json"]
    status, output = await draw(picture)
    assert status == 1
    assert f"Check home_assistant.url in {config_file}: http or https" in output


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


@pytest.mark.parametrize("read_at", [2, 12, 20])
@pytest.mark.parametrize(
    ("condition", "by_day", "by_night"),
    [
        ("partlycloudy", "partly", "partly-night"),
        ("sunny", "sun", "moon"),
        ("rainy", "rain", "rain"),
    ],
)
async def test_weather_has_the_moon_at_night(
    source: Source,
    fake_ha: FakeHomeAssistant,
    read_at: int,
    condition: str,
    by_day: str,
    by_night: str,
) -> None:
    now = datetime(2026, 12, 29, read_at, 5, tzinfo=ZoneInfo("America/Los_Angeles"))

    def following(hour: int) -> str:
        time = now.replace(hour=hour, minute=30)
        return (time if time > now else time + timedelta(days=1)).astimezone(UTC).isoformat()

    sun = {"next_rising": following(7), "next_setting": following(17)}
    fake_ha.states["sun.sun"] = {"state": "junk", "attributes": sun}
    fake_ha.states["weather.home"] = {"state": condition}
    for i, row in enumerate(fake_ha.forecast["service_response"]["weather.home"]["forecast"]):
        row["condition"] = condition
        row["datetime"] = (now.replace(minute=0) + timedelta(hours=i)).isoformat()
    snapshot = await source.read(now)
    light = {"8 AM": by_day, "Noon": by_day, "4 PM": by_day}
    assert snapshot.weather == (by_day if read_at == 12 else by_night)
    assert len(snapshot.forecast) == 3
    for hour in snapshot.forecast:
        assert hour.weather == light.get(hour.label, by_night)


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


@pytest.mark.parametrize(
    ("forecast", "station_says", "weather", "text"),
    [
        ("partlycloudy", "rain", "rain", "Rain"),
        ("partlycloudy", "rain_hail", "snow", "Hail"),
        ("unavailable", "rain", "rain", "Rain"),
        ("rainy", "rain", "rain", "Rain until 10 AM"),
        ("lightning-rainy", "rain", "storm", "Storms until 10 AM"),
        ("pouring", "none", "cloud", "Rain at 8 AM"),
        ("snowy", "none", "snow", "Snow until 10 AM"),
        ("unavailable", "none", "unknown", ""),
        ("cloudy", "unavailable", "cloud", "Rain at 8 AM"),
        ("cloudy", None, "cloud", "Rain at 8 AM"),
    ],
)
async def test_weather_station_knows_what_is_falling(
    station: Source,
    fake_ha: FakeHomeAssistant,
    forecast: str,
    station_says: str | None,
    weather: str,
    text: str,
) -> None:
    for row in fake_ha.forecast["service_response"]["weather.home"]["forecast"][3:]:
        row["condition"] = "cloudy"
    fake_ha.states["weather.home"] = {"state": forecast}
    fake_ha.states["sensor.falling"] = {"state": station_says}
    snapshot = await station.read(NOW)
    assert (snapshot.weather, snapshot.weather_text) == (weather, text)


async def test_drizzle_does_not_come_and_go(station: Source, fake_ha: FakeHomeAssistant) -> None:
    fake_ha.states["weather.home"] = {"state": "cloudy"}
    shown = []
    for minutes, falling in (
        (0, "none"),
        (1, "rain"),
        (5, "none"),
        (9, "rain"),
        (18, "none"),
        (19, "none"),
    ):
        fake_ha.states["sensor.falling"] = {"state": falling}
        shown.append((await station.read(NOW + timedelta(minutes=minutes))).weather)
    assert shown == ["cloud", "rain", "rain", "rain", "rain", "cloud"]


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
    assert render(snapshot, NOW.time(), Scene('<svg xmlns="http://www.w3.org/2000/svg"/>'))
