import re
import secrets
import tomllib
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    ValidationError,
    model_validator,
)

from fox_dash.snapshot import TileIcon, Weather

DAY = 24 * 60  # minutes
TILE_DOMAINS = ("binary_sensor", "cover", "fan", "input_boolean", "light", "switch")


# What to say in place of pydantic's words, which are for programmers
ADVICE = {
    "extra_forbidden": "isn't a setting; check the spelling",
    "string_pattern_mismatch": "should be an entity ID, like sensor.room or weather.home",
    "tuple_type": "should be a list, in [ ]; tiles use [[tile]]",
}


class ConfigError(Exception):
    """A mistake in the config, worded for the person who has to fix it."""


def _tile_domain(entity: str) -> str:
    if entity.split(".")[0] not in TILE_DOMAINS:
        raise ValueError(f"a tile can show {', '.join(TILE_DOMAINS)}")
    return entity


Entity = Annotated[str, Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_]+$")]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HomeAssistantConfig(_Section):
    url: HttpUrl
    token_file: Path


class Co2Source(_Section):
    entity: Entity
    estimated: bool = False


def _co2_source(value: Any) -> Any:
    return {"entity": value} if isinstance(value, str) else value


class Room(_Section):
    temperature: tuple[Entity, ...] = ()
    humidity: tuple[Entity, ...] = ()
    co2: tuple[Annotated[Co2Source, BeforeValidator(_co2_source)], ...] = ()


class Outside(_Section):
    temperature: tuple[Entity, ...] = ()
    precipitation: tuple[Entity, ...] = ()
    weather: Annotated[str, Field(pattern=r"^weather\.[a-z0-9_]+$")] | None = None


class TileConfig(_Section):
    entity: Annotated[Entity, AfterValidator(_tile_domain)]
    name: str
    icon: TileIcon


class ServerConfig(_Section):
    port: Annotated[int, Field(ge=1, le=65535)] = 8080


def _mac(value: Any) -> Any:
    if not isinstance(value, str) or not re.fullmatch(
        r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}", value
    ):
        raise ValueError("should look like AA:BB:CC:DD:EE:FF")
    return value.upper().replace("-", ":")


class Kit(_Section):
    mac: Annotated[str, BeforeValidator(_mac)] | None = None
    power: Literal["auto", "plugged", "battery"] = "auto"
    # The firmware has no lower limit of its own.
    plugged_seconds: Annotated[int, Field(ge=15, le=86400)] = 30
    battery_seconds: Annotated[int, Field(ge=15, le=86400)] = 900


def day_of_year(day: date) -> int:
    """From 0, and the same every year: 29 February always has its place."""
    return day.replace(year=2000).timetuple().tm_yday - 1


def _month_and_day(value: Any) -> Any:
    try:
        return day_of_year(date.fromisoformat(f"2000-{value}"))
    except ValueError:
        raise ValueError("should be a month and a day, like 12-31") from None


MonthAndDay = Annotated[int, BeforeValidator(_month_and_day)]


class SceneConfig(_Section):
    file: Path
    first: Annotated[MonthAndDay, Field(alias="from")]
    last: Annotated[MonthAndDay, Field(alias="to")]
    title: str | None = None
    all_day: bool = True


class PackScene(SceneConfig):
    all_day: bool = False


class MoodConfig(_Section):
    file: Path
    when: Annotated[
        tuple[Weather | Literal["morning", "day", "bedtime", "asleep", "hot"], ...],
        Field(min_length=1),
    ]


class Pack(_Section):
    default: Path
    scenes: Annotated[tuple[PackScene, ...], Field(alias="scene")] = ()
    moods: Annotated[tuple[MoodConfig, ...], Field(alias="mood")] = ()


def _minutes(value: Any) -> Any:
    try:
        time = datetime.strptime(value, "%H:%M")
    except (TypeError, ValueError):
        raise ValueError('should be a time in quotes, like "21:30"') from None
    return time.hour * 60 + time.minute


Minutes = Annotated[int, BeforeValidator(_minutes)]


class Hours(_Section):
    """When each part of the day starts, in minutes from midnight."""

    morning: Minutes = 6 * 60
    day: Minutes = 9 * 60
    bedtime: Minutes = 21 * 60
    asleep: Minutes = 23 * 60

    def part(self, minutes: int) -> str:
        return min(self, key=lambda part: (minutes - part[1]) % DAY)[0]

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        since_morning = [(start - self.morning) % DAY for _, start in self]
        if since_morning != sorted(set(since_morning)):
            raise ValueError("should go morning, day, bedtime, asleep, each at its own time")
        return self


class ArtConfig(_Section):
    pack: str = "fox"
    hours: Hours = Hours()
    hot: float | None = None
    scenes: Annotated[tuple[SceneConfig, ...], Field(alias="scene")] = ()


class Config(_Section):
    title: str
    home_assistant: HomeAssistantConfig
    room: Room = Room()
    outside: Outside = Outside()
    server: ServerConfig = ServerConfig()
    kit: Kit = Kit()
    art: ArtConfig = ArtConfig()
    tiles: Annotated[tuple[TileConfig, ...], Field(alias="tile", max_length=5)] = ()


def read_toml[M: BaseModel](path: Path, model: type[M]) -> M:
    try:
        return model.model_validate(tomllib.loads(path.read_text()))
    except OSError as e:
        raise ConfigError(f"can't read {e.filename}: {e.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} isn't valid TOML: {e}") from None
    except ValidationError as e:
        lines = [
            f"{'.'.join(map(str, x['loc']))}: {ADVICE.get(x['type'], x['msg'])}" for x in e.errors()
        ]
        raise ConfigError("\n".join([f"{path} has mistakes:", *lines])) from None


def load(path: Path) -> tuple[Config, SecretStr]:
    """The config, and the token from the file it names, relative to the config."""
    config = read_toml(path, Config)
    try:
        token = (path.parent / config.home_assistant.token_file).read_text().strip()
    except OSError as e:
        raise ConfigError(f"can't read {e.filename}: {e.strerror}") from None
    except UnicodeDecodeError:
        token = ""
    if not token or not token.isascii() or not token.isprintable():
        raise ConfigError(f"{config.home_assistant.token_file} doesn't hold a token")
    return config, SecretStr(token)


def kit_key(path: Path) -> str:
    """The key the kit is given at setup, made on the first run."""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("x") as file:
            path.chmod(0o600)
            file.write(secrets.token_hex(16))
    except FileExistsError:
        pass
    except OSError as e:
        raise ConfigError(f"can't make {path}: {e.strerror}") from None
    try:
        key = path.read_text().strip()
    except OSError as e:
        raise ConfigError(f"can't read {path}: {e.strerror}") from None
    if len(key) < 16 or not key.isalnum():
        raise ConfigError(f"{path} is damaged; delete it, start again, and set the kit up again")
    return key
