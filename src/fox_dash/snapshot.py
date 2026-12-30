"""What the panel shows, as plain values. None is a reading that is missing."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

type Weather = Literal[
    "sun",
    "moon",
    "partly",
    "partly-night",
    "cloud",
    "rain",
    "snow",
    "storm",
    "fog",
    "wind",
    "unknown",
]
type TileIcon = Literal["lamp", "string", "fan", "blinds", "window", "computer", "plug"]


@dataclass(frozen=True)
class Co2:
    ppm: int
    estimated: bool = False


@dataclass(frozen=True)
class Forecast:
    label: str
    weather: Weather
    temperature: int | None


@dataclass(frozen=True)
class Tile:
    name: str
    state: str
    icon: TileIcon
    on: bool | None = False  # None when the device isn't answering


@dataclass(frozen=True)
class Snapshot:
    title: str
    today: date
    inside: int | None = None
    humidity: int | None = None
    co2: Co2 | None = None
    history: tuple[float, ...] = ()  # the last 24 hours, evenly spaced, oldest first
    outside: int | None = None
    weather: Weather = "unknown"
    weather_text: str = ""
    forecast: tuple[Forecast, ...] = ()  # up to three
    tiles: tuple[Tile, ...] = ()
    battery_quarters: int | None = None
