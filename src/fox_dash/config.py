import tomllib
from pathlib import Path
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    ValidationError,
)

from fox_dash.snapshot import TileIcon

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
    weather: Annotated[str, Field(pattern=r"^weather\.[a-z0-9_]+$")] | None = None


class TileConfig(_Section):
    entity: Annotated[Entity, AfterValidator(_tile_domain)]
    name: str
    icon: TileIcon


class Config(_Section):
    title: str
    home_assistant: HomeAssistantConfig
    room: Room = Room()
    outside: Outside = Outside()
    tiles: Annotated[tuple[TileConfig, ...], Field(alias="tile", max_length=5)] = ()


def load(path: Path) -> tuple[Config, SecretStr]:
    """The config, and the token from the file it names, relative to the config."""
    try:
        config = Config.model_validate(tomllib.loads(path.read_text()))
        token = (path.parent / config.home_assistant.token_file).read_text().strip()
    except OSError as e:
        raise ConfigError(f"can't read {e.filename}: {e.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} isn't valid TOML: {e}") from None
    except ValidationError as e:
        lines = [
            f"{'.'.join(map(str, x['loc']))}: {ADVICE.get(x['type'], x['msg'])}" for x in e.errors()
        ]
        raise ConfigError("\n".join([f"{path} has mistakes:", *lines])) from None
    if not token or not token.isascii() or not token.isprintable():
        raise ConfigError(f"{config.home_assistant.token_file} doesn't hold a token")
    return config, SecretStr(token)
