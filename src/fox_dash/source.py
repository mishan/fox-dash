"""Turns what Home Assistant says into a snapshot."""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from functools import partial
from itertools import dropwhile, groupby
from typing import Any
from zoneinfo import ZoneInfo

from fox_dash.config import Config, TileConfig
from fox_dash.ha import HomeAssistant, HomeAssistantError, TokenRefusedError
from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile, Weather

log = logging.getLogger(__name__)

READ_SLOWLY = timedelta(minutes=10)
RETRY = timedelta(minutes=1)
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
    "partlycloudy-night": ("partly-night", "Partly cloudy"),
    "pouring": ("rain", "Rain"),
    "rainy": ("rain", "Rain"),
    "snowy": ("snow", "Snow"),
    "snowy-rainy": ("snow", "Sleet"),
    "sunny": ("sun", "Sunny"),
    "windy": ("wind", "Windy"),
    "windy-variant": ("wind", "Windy"),
}
# Home Assistant has a word of its own only for a clear night.
AT_NIGHT = {"partlycloudy": "partlycloudy-night", "sunny": "clear-night"}
SUN = "sun.sun"
# What a weather station says is falling. "none" doesn't rule out snow, which some can't sense.
FALLING = {"rain": "rainy", "hail": "hail", "rain_hail": "hail"}
STOPPED_AFTER = timedelta(minutes=10)  # so that a drizzle doesn't come and go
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


def with_station(forecast: str | None, falling: str) -> str | None:
    """The forecast's condition for now, put right by what a weather station says is falling."""
    words = CONDITIONS[forecast][1] if forecast else ""
    if falling == "none":
        return "cloudy" if words == "Rain" else forecast
    if falling == "rain" and words in WET:
        return forecast
    return FALLING[falling]


def clock(time: datetime) -> str:
    if time.minute:
        return f"{time.hour % 12 or 12}:{time:%M %p}"
    if time.hour % 12 == 0:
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


def is_night(time: datetime, sun: Any) -> bool:
    """By the next sunrise and sunset, which are close enough to any other day's."""
    rising = _time(_get(sun, "attributes", "next_rising"), UTC)
    setting = _time(_get(sun, "attributes", "next_setting"), UTC)
    if not rising or not setting:
        return False
    day = timedelta(days=1)
    return (time - rising) % day >= (setting - rising) % day


def as_seen(condition: str, time: datetime, sun: Any) -> str:
    return AT_NIGHT.get(condition, condition) if is_night(time, sun) else condition


def upcoming(hours: Iterable[Hour], now: datetime, sun: Any) -> tuple[Forecast, ...]:
    later = dropwhile(lambda h: h.time < now + timedelta(hours=1), hours)
    by_hour = groupby(later, key=lambda h: (h.time.date(), h.time.hour))
    picked = [next(rows) for (_, hour), rows in by_hour if hour % FORECAST_EVERY_HOURS == 0]
    return tuple(
        Forecast(
            clock(h.time),
            CONDITIONS[as_seen(h.condition, h.time, sun)][0],
            settle(None, h.temperature, 0),
        )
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


class SlowRead[T]:
    """Something read every ten minutes, that the rest of the panel can do without."""

    def __init__(self, name: str, empty: T, keep: timedelta) -> None:
        self.value = empty
        self._name, self._empty, self._keep = name, empty, keep
        self._due = self._read = datetime.min.replace(tzinfo=UTC)
        self._refused = False
        self._failing = False

    async def refresh(self, now: datetime, ask: Callable[[], Awaitable[T]]) -> None:
        if now >= self._due and not self._refused:
            try:
                self.value = await ask()
                self._read, self._due, self._failing = now, now + READ_SLOWLY, False
            except HomeAssistantError as e:
                self._due = now + RETRY
                # Home Assistant may count refusals toward a ban, so don't collect them.
                self._refused = isinstance(e, TokenRefusedError)
                if not self._failing:
                    log.warning("no %s: %s", self._name, e)
                self._failing = True
        if now - self._read > self._keep:
            self.value = self._empty


class Source:
    """Reads Home Assistant, remembering what is shown so that noise doesn't change it."""

    def __init__(self, config: Config, home_assistant: HomeAssistant) -> None:
        self._config = config
        self._ha = home_assistant
        self.zone: tzinfo = UTC  # Home Assistant's, once read
        self._shown = Snapshot("", datetime.min.date())
        self._history = SlowRead[tuple[float, ...]]("history", (), keep=timedelta(hours=1))
        self._hours = SlowRead[tuple[Hour, ...]]("forecast", (), keep=timedelta(days=1))
        self._missing: set[str] = set()
        self._fell = ("", datetime.min.replace(tzinfo=UTC))  # what last fell, and when

    async def read(self, now: datetime) -> Snapshot:
        """The room as it is now. Raises HomeAssistantError if that can't be found out."""
        # First and alone: a refused token then costs one refusal, not one for every entity.
        self.zone = await self._time_zone()
        now = now.astimezone(self.zone)
        room, outside = self._config.room, self._config.outside
        wanted = {
            *room.temperature,
            *room.humidity,
            *(source.entity for source in room.co2),
            *outside.temperature,
            *outside.precipitation,
            *([outside.weather, SUN] if outside.weather else []),
            *(tile.entity for tile in self._config.tiles),
        }
        states = dict(zip(wanted, await self._states(wanted), strict=True))
        self._report_missing({entity for entity, state in states.items() if state is None} - {SUN})

        def value(entity: str, low: float, high: float) -> float | None:
            return number(_get(states[entity], "state"), low, high)

        def first(entities: Iterable[str], low: float, high: float) -> float | None:
            return next((v for e in entities if (v := value(e, low, high)) is not None), None)

        inside_entity = next((e for e in room.temperature if value(e, -99, 199) is not None), None)
        if room.temperature:
            await self._history.refresh(now, partial(self._read_history, inside_entity, now))
        if outside.weather:
            await self._hours.refresh(now, partial(self._read_forecast, outside.weather))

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
        sun = states.get(SUN)
        now_condition = condition(_get(weather, "state"))
        hours = self._hours.value
        falling = self._falling([_get(states[e], "state") for e in outside.precipitation], now)
        if falling:
            expected, now_condition = now_condition, with_station(now_condition, falling)
            if falling != "none" and now_condition != expected:
                hours = ()  # a forecast that missed the rain can't say when it ends
        if now_condition:
            now_condition = as_seen(now_condition, now, sun)
        outdoors = first(outside.temperature, -99, 199)
        if outdoors is None:
            outdoors = temperature(_get(weather, "attributes", "temperature"))
        self._shown = Snapshot(
            title=self._config.title,
            today=now.date(),
            inside=inside,
            humidity=settle(shown.humidity, first(room.humidity, 0, 100), gap=2),
            co2=Co2(ppm, co2_source.estimated) if co2_source and ppm is not None else None,
            history=self._history.value if inside is None else (*self._history.value, inside),
            outside=settle(shown.outside, outdoors, gap=0.7),
            weather=CONDITIONS[now_condition][0] if now_condition else "unknown",
            weather_text=weather_text(now_condition, hours, now) if now_condition else "",
            forecast=upcoming(self._hours.value, now, sun),
            tiles=tuple(tile(t, states[t.entity]) for t in self._config.tiles),
        )
        return self._shown

    def _falling(self, answers: Iterable[Any], now: datetime) -> str | None:
        """A key of FALLING or "none", from the first station that knows."""
        falling = next((a for a in answers if a == "none" or a in list(FALLING)), None)
        if falling in FALLING:
            self._fell = falling, now
        what, when = self._fell
        return what if falling == "none" and now - when < STOPPED_AFTER else falling

    async def _time_zone(self) -> tzinfo:
        name = await self._ha.time_zone()
        try:
            return ZoneInfo(name)
        except (KeyError, ValueError, OSError) as e:
            raise HomeAssistantError("Home Assistant's time zone isn't known here") from e

    async def _states(self, entities: Iterable[str]) -> list[Any]:
        answers = await asyncio.gather(
            *(self._ha.state(entity) for entity in entities), return_exceptions=True
        )
        errors = [answer for answer in answers if isinstance(answer, BaseException)]
        for error in sorted(errors, key=lambda e: not isinstance(e, TokenRefusedError)):
            raise error
        return answers

    async def _read_history(self, entity: str | None, now: datetime) -> tuple[float, ...]:
        if entity is None:
            raise HomeAssistantError("no inside sensor has a reading")
        start = now.astimezone(UTC) - timedelta(days=1)
        return history_line(await self._ha.history(entity, start), now)

    async def _read_forecast(self, entity: str) -> tuple[Hour, ...]:
        return forecast_hours(await self._ha.hourly_forecast(entity), entity, self.zone)

    def _report_missing(self, missing: set[str]) -> None:
        for entity in sorted(missing - self._missing):
            log.warning("Home Assistant has no entity %s", entity)
        self._missing = missing
