"""Turns what Home Assistant says into a snapshot."""

import asyncio
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import dropwhile
from typing import Any
from zoneinfo import ZoneInfo

from fox_dash.config import Config, TileConfig
from fox_dash.ha import HomeAssistant, HomeAssistantError, TokenRefusedError
from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile, Weather

log = logging.getLogger(__name__)

SLOW_READ_EVERY = timedelta(minutes=10)
SLOW_READ_RETRY = timedelta(minutes=1)
HISTORY_KEPT = timedelta(hours=1)
HISTORY_STEP = timedelta(minutes=30)
FORECAST_EVERY_HOURS = 4
LOOK_AHEAD = timedelta(hours=12)

# Home Assistant's condition: the icon, and the words for it now
CONDITIONS: dict[str, tuple[Weather, str]] = {
    "clear-night": ("moon", "Clear"),
    "cloudy": ("cloud", "Cloudy"),
    "exceptional": ("unknown", "Unusual weather"),
    "fog": ("fog", "Foggy"),
    "hail": ("snow", "Hail"),
    "lightning": ("storm", "Storms"),
    "lightning-rainy": ("storm", "Storms"),
    "partlycloudy": ("partly", "Partly cloudy"),
    "pouring": ("rain", "Rain"),
    "rainy": ("rain", "Rain"),
    "snowy": ("snow", "Snow"),
    "snowy-rainy": ("snow", "Sleet"),
    "sunny": ("sun", "Sunny"),
    "windy": ("wind", "Windy"),
    "windy-variant": ("wind", "Windy"),
}
WET = {"Hail", "Rain", "Sleet", "Snow", "Storms"}
OPENINGS = ("door", "garage_door", "opening", "window")


def _get(value: Any, *keys: str) -> Any:
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def number(value: Any, low: float, high: float) -> float | None:
    """The reading, or None if it isn't a number a sensor could mean."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        reading = float(value)
    except (ValueError, OverflowError):
        return None
    return reading if math.isfinite(reading) and low <= reading <= high else None


def temperature(value: Any) -> float | None:
    return number(value, -99, 199)


def settle(shown: int | None, reading: float | None, gap: float, step: int = 1) -> int | None:
    """What to show: the same as before until the reading is at least the gap away from it."""
    if reading is None:
        return None
    if shown is not None and abs(reading - shown) < gap:
        return shown
    return round(reading / step) * step


def condition(value: Any) -> str | None:
    return value if isinstance(value, str) and value in CONDITIONS else None


def _time(value: Any, zone: tzinfo) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        time = datetime.fromisoformat(value)
        return time.astimezone(zone) if time.tzinfo else None
    except (ValueError, OverflowError):
        return None


def history_line(answer: Any, now: datetime) -> tuple[float, ...]:
    """The reading at each half hour of the last day, on the clock so that past points stay put."""
    records = answer[0] if isinstance(answer, list) and answer else None
    changes = sorted(
        (time, reading)
        for record in (records if isinstance(records, list) else [])
        if (time := _time(_get(record, "last_changed"), UTC))
        if (reading := temperature(_get(record, "state"))) is not None
    )
    now = now.astimezone(UTC)
    last = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0)
    line = []
    for steps_back in reversed(range(48)):
        at = last - steps_back * HISTORY_STEP
        if known := [reading for time, reading in changes if time <= at]:
            line.append(known[-1])
    return tuple(line)


@dataclass(frozen=True)
class Hour:
    time: datetime
    condition: str
    temperature: float | None


def forecast_hours(answer: Any, entity: str, zone: tzinfo) -> tuple[Hour, ...]:
    rows = _get(answer, "service_response", entity, "forecast")
    hours = [
        Hour(time, words, temperature(_get(row, "temperature")))
        for row in (rows if isinstance(rows, list) else [])
        if (time := _time(_get(row, "datetime"), zone))
        if (words := condition(_get(row, "condition")))
    ]
    return tuple(sorted(hours, key=lambda hour: hour.time))


def clock(time: datetime) -> str:
    if time.minute == 0 and time.hour % 12 == 0:
        return "Noon" if time.hour else "Midnight"
    return f"{time.hour % 12 or 12} {time:%p}"


def weather_text(condition: str, hours: Iterable[Hour], now: datetime) -> str:
    """The weather now, and when it next turns wet or dry."""
    _, words = CONDITIONS[condition]
    ahead = [h for h in hours if now < h.time <= now + LOOK_AHEAD]
    if words in WET:
        dry = next((h for h in ahead if CONDITIONS[h.condition][1] not in WET), None)
        return f"{words} until {clock(dry.time)}" if dry else words
    wet = next((h for h in ahead if CONDITIONS[h.condition][1] in WET), None)
    return f"{CONDITIONS[wet.condition][1]} at {clock(wet.time)}" if wet else words


def upcoming(hours: Iterable[Hour], now: datetime) -> tuple[Forecast, ...]:
    later = dropwhile(lambda h: h.time < now + timedelta(hours=1), hours)
    picked = [h for h in later if h.time.hour % FORECAST_EVERY_HOURS == 0 and h.time.minute == 0]
    return tuple(
        Forecast(clock(h.time), CONDITIONS[h.condition][0], settle(None, h.temperature, 0))
        for h in picked[:3]
    )


def tile(config: TileConfig, state: Any) -> Tile:
    domain, value = config.entity.split(".")[0], _get(state, "state")
    text, on = "--", None
    if domain == "cover" and value in ("open", "opening", "closed", "closing"):
        text, on = value.capitalize(), False
    elif domain != "cover" and value in ("on", "off"):
        on = value == "on"
        text = value.capitalize()
        if domain == "binary_sensor" and _get(state, "attributes", "device_class") in OPENINGS:
            text = "Open" if on else "Closed"
        level = None
        if domain == "light":
            level = number(_get(state, "attributes", "brightness"), 1, 255)
            level = level and level / 255 * 100
        elif domain == "fan":
            level = number(_get(state, "attributes", "percentage"), 1, 100)
        if on and level:
            text = f"On, {max(1, round(level))}%"
    return Tile(config.name, text, config.icon, on)


class Source:
    """Reads Home Assistant, remembering what is shown so that noise doesn't change it."""

    def __init__(self, config: Config, home_assistant: HomeAssistant) -> None:
        self._config = config
        self._ha = home_assistant
        self._zone: tzinfo | None = None
        self._shown = Snapshot("", datetime.min.date())
        self._history: tuple[float, ...] = ()
        self._history_read: datetime | None = None
        self._hours: tuple[Hour, ...] = ()
        self._slow_read_due: datetime | None = None
        self._missing: set[str] = set()

    async def read(self, now: datetime) -> Snapshot:
        """The room as it is now. Raises HomeAssistantError if that can't be found out."""
        if self._zone is None:
            self._zone = await self._time_zone()
        now = now.astimezone(self._zone)
        room, outside = self._config.room, self._config.outside
        wanted = {
            *room.temperature,
            *room.humidity,
            *(source.entity for source in room.co2),
            *outside.temperature,
            *([outside.weather] if outside.weather else []),
            *(tile.entity for tile in self._config.tiles),
        }
        states = dict(zip(wanted, await self._states(wanted), strict=True))
        self._report_missing({entity for entity, state in states.items() if state is None})

        def value(entity: str, low: float, high: float) -> float | None:
            return number(_get(states[entity], "state"), low, high)

        def first(entities: Iterable[str], low: float, high: float) -> float | None:
            return next((v for e in entities if (v := value(e, low, high)) is not None), None)

        inside_entity = next((e for e in room.temperature if value(e, -99, 199) is not None), None)
        await self._read_slowly(inside_entity, now)

        shown = self._shown
        inside = settle(shown.inside, first(room.temperature, -99, 199), gap=0.7)
        co2_source = next((s for s in room.co2 if value(s.entity, 0, 99_999) is not None), None)
        ppm = settle(
            shown.co2.ppm if shown.co2 else None,
            value(co2_source.entity, 0, 99_999) if co2_source else None,
            gap=40,
            step=50,
        )
        weather = states[outside.weather] if outside.weather else None
        now_condition = condition(_get(weather, "state"))
        outdoors = first(outside.temperature, -99, 199)
        if outdoors is None:
            outdoors = temperature(_get(weather, "attributes", "temperature"))
        self._shown = Snapshot(
            title=self._config.title,
            today=now.date(),
            inside=inside,
            humidity=settle(shown.humidity, first(room.humidity, 0, 100), gap=2),
            co2=Co2(ppm, co2_source.estimated) if co2_source and ppm is not None else None,
            history=self._history if inside is None else (*self._history, inside),
            outside=settle(shown.outside, outdoors, gap=0.7),
            weather=CONDITIONS[now_condition][0] if now_condition else "unknown",
            weather_text=weather_text(now_condition, self._hours, now) if now_condition else "",
            forecast=upcoming(self._hours, now),
            tiles=tuple(tile(t, states[t.entity]) for t in self._config.tiles),
        )
        return self._shown

    async def _time_zone(self) -> tzinfo:
        name = await self._ha.time_zone()
        try:
            return ZoneInfo(name)
        except (ValueError, OSError) as e:
            raise HomeAssistantError("Home Assistant's time zone isn't known here") from e

    async def _states(self, entities: Iterable[str]) -> list[Any]:
        answers = await asyncio.gather(
            *(self._ha.state(entity) for entity in entities), return_exceptions=True
        )
        errors = [answer for answer in answers if isinstance(answer, BaseException)]
        for error in sorted(errors, key=lambda e: not isinstance(e, TokenRefusedError)):
            raise error
        return answers

    async def _read_slowly(self, inside: str | None, now: datetime) -> None:
        """History and forecast. Without them the rest is still worth showing."""
        if self._slow_read_due and now < self._slow_read_due:
            return
        self._slow_read_due = now + SLOW_READ_EVERY
        weather = self._config.outside.weather
        try:
            if inside:
                answer = await self._ha.history(inside, now - timedelta(days=1))
                self._history, self._history_read = history_line(answer, now), now
            if weather:
                answer = await self._ha.hourly_forecast(weather)
                self._hours = forecast_hours(answer, weather, now.tzinfo or UTC)
        except HomeAssistantError as e:
            # The token has just worked for the states, so a refusal is about this request alone.
            if not isinstance(e, TokenRefusedError):
                self._slow_read_due = now + SLOW_READ_RETRY
            if self._history_read and now - self._history_read > HISTORY_KEPT:
                self._history = ()
            log.warning("no history or forecast: %s", e)

    def _report_missing(self, missing: set[str]) -> None:
        for entity in sorted(missing - self._missing):
            log.warning("Home Assistant has no entity %s", entity)
        self._missing = missing
