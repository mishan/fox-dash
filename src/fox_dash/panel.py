"""Decides which picture the kit gets, and when it needs a new one."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, time

from fox_dash.art import Scene
from fox_dash.render import render
from fox_dash.snapshot import Snapshot

REDRAW_AFTER = 15 * 60
STALE_AFTER = 60 * 60


@dataclass(frozen=True)
class _Drawn:
    snapshot: Snapshot
    at: datetime
    scene: Scene
    stale: bool = False
    notice: str | None = None


def _seconds(since: datetime, now: datetime) -> float:
    # Subtracting local times would be an hour out when the clocks change.
    return now.timestamp() - since.timestamp()


class Panel:
    """Times are in the zone they are shown in."""

    def __init__(self, title: str, scene: Callable[[Snapshot | None, time], Scene]) -> None:
        self.battery_quarters: int | None = None
        self.name = ""
        self.picture = b""
        self._title = title
        self._scene = scene
        self._drawn: _Drawn | None = None
        self._answered: tuple[Snapshot, datetime] | None = None

    def rename(self) -> None:
        """Makes the kit draw the picture again, for when something has covered it."""
        # The firmware clears out old pictures by the first 13 characters, and cuts names at 31.
        self.name = f"fox-dash-panel-{secrets.token_hex(6)}"

    def answered(self, snapshot: Snapshot, now: datetime) -> None:
        self._answered = snapshot, now
        snapshot = replace(snapshot, battery_quarters=self.battery_quarters)
        scene = self._scene(snapshot, now.time())
        drawn = self._drawn
        if (
            drawn is None
            or drawn.stale
            or drawn.notice
            or drawn.snapshot != snapshot
            or drawn.scene != scene
            or _seconds(drawn.at, now) >= REDRAW_AFTER
        ):
            self._draw(_Drawn(snapshot, now, scene))

    def unanswered(self, reason: str, now: datetime) -> None:
        if self._answered is None:
            if self._drawn is None or self._drawn.notice != reason:
                scene = self._scene(None, now.time())
                self._draw(_Drawn(Snapshot(self._title, now.date()), now, scene, notice=reason))
            return
        snapshot, last = self._answered
        if _seconds(last, now) >= STALE_AFTER and self._drawn and not self._drawn.stale:
            snapshot = replace(snapshot, battery_quarters=self.battery_quarters)
            self._draw(_Drawn(snapshot, last, self._drawn.scene, stale=True))

    def _draw(self, new: _Drawn) -> None:
        self.picture = render(
            new.snapshot, new.at.time(), new.scene, stale=new.stale, notice=new.notice
        )
        self.rename()
        self._drawn = new
