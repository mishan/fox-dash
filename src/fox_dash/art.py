"""Chooses the scene, from an art pack and the owner's own scenes."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import time
from pathlib import Path

from resvg_py import svg_to_bytes

from fox_dash.config import ArtConfig, ConfigError, Pack, SceneConfig, day_of_year, read_toml
from fox_dash.snapshot import Snapshot

BUNDLED = Path(__file__).with_name("art")
DAYS = 366


@dataclass(frozen=True)
class Scene:
    svg: str
    title: str | None = None
    all_day: bool = True  # whatever the hour and the weather


class Art:
    def __init__(self, folder: Path, config: ArtConfig) -> None:
        """Files the config names are relative to the folder it is in."""
        folders = (folder / config.pack, BUNDLED / config.pack)
        pack_folder = next((f for f in folders if (f / "pack.toml").exists()), None)
        if pack_folder is None:
            raise ConfigError(
                f'art.pack: no pack called "{config.pack}": use fox, or a folder with a pack.toml '
                "beside the config"
            )
        pack = read_toml(pack_folder / "pack.toml", Pack)
        self._default = _read(pack_folder / pack.default)
        self._by_day = _by_day(pack_folder, pack.scenes) | _by_day(folder, config.scenes)
        self._moods = [(set(mood.when), _read(pack_folder / mood.file)) for mood in pack.moods]
        self._hours, self._hot = config.hours, config.hot

    def scene(self, snapshot: Snapshot | None, at: time) -> Scene:
        """The pack's default when there is no snapshot yet."""
        if snapshot is None:
            return self._default
        of_the_day = self._by_day.get(day_of_year(snapshot.today), self._default)
        if of_the_day.all_day:
            return of_the_day
        now = {snapshot.weather, self._hours.part(at.hour * 60 + at.minute)}
        if self._is_hot(snapshot):
            now.add("hot")
        return next((scene for when, scene in self._moods if when & now), of_the_day)

    def _is_hot(self, snapshot: Snapshot) -> bool:
        if self._hot is None or snapshot.outside is None:
            return False
        return snapshot.outside >= self._hot and snapshot.weather in ("sun", "partly")


def _read(file: Path, title: str | None = None, *, all_day: bool = False) -> Scene:
    try:
        svg = file.read_text()
        svg_to_bytes(svg_string=svg, skip_system_fonts=True)
    except OSError as e:
        raise ConfigError(f"can't read {file}: {e.strerror}") from None
    except ValueError as e:
        raise ConfigError(f"{file} isn't a drawing: {e}") from None
    return Scene(svg, title, all_day)


def _by_day(folder: Path, scenes: Sequence[SceneConfig]) -> dict[int, Scene]:
    def length(scene: SceneConfig) -> int:
        return (scene.last - scene.first) % DAYS + 1

    chosen: dict[int, SceneConfig] = {}
    for scene in sorted(scenes, key=length):
        for i in range(length(scene)):
            other = chosen.setdefault((scene.first + i) % DAYS, scene)
            if other is not scene and length(other) == length(scene):
                raise ConfigError(
                    f"{other.file} and {scene.file} in {folder} cover the same day, and as many "
                    "days: make one shorter"
                )
    drawn = {
        scene: _read(folder / scene.file, scene.title, all_day=scene.all_day) for scene in scenes
    }
    return {day: drawn[scene] for day, scene in chosen.items()}
