"""Decides which picture the kit gets, and when it needs a new one."""

import secrets
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from fox_dash.render import render
from fox_dash.snapshot import Snapshot

REDRAW_AFTER = timedelta(minutes=15)
STALE_AFTER = timedelta(hours=1)
KEEP_PICTURES = 4


@dataclass(frozen=True)
class _Drawn:
    snapshot: Snapshot
    at: datetime
    stale: bool = False
    notice: str = ""


class Panel:
    """Times are in the zone they are shown in."""

    def __init__(self, title: str, scene: Callable[[], str]) -> None:
        self.battery_quarters: int | None = None
        self._title = title
        self._scene = scene
        self._pictures: OrderedDict[str, bytes] = OrderedDict()
        self._drawn: _Drawn | None = None
        self._answered: tuple[Snapshot, datetime] | None = None

    @property
    def name(self) -> str:
        return next(reversed(self._pictures))

    def picture(self, name: str) -> bytes:
        """The current picture stands in for one that is gone: a 404 would put an error on the
        panel."""
        return self._pictures.get(name) or self._pictures[self.name]

    def rename(self) -> None:
        """Makes the kit draw the picture again, for when something has covered it."""
        self._add(self._pictures[self.name])

    def answered(self, snapshot: Snapshot, now: datetime) -> None:
        self._answered = snapshot, now
        snapshot = replace(snapshot, battery_quarters=self.battery_quarters)
        drawn = self._drawn
        if (
            drawn is None
            or drawn.stale
            or drawn.snapshot != snapshot
            or now - drawn.at >= REDRAW_AFTER
        ):
            self._draw(_Drawn(snapshot, now))

    def unanswered(self, reason: str, now: datetime) -> None:
        if self._answered is None:
            if self._drawn is None or self._drawn.notice != reason:
                self._draw(_Drawn(Snapshot(self._title, now.date()), now, notice=reason))
        elif now - self._answered[1] >= STALE_AFTER and self._drawn and not self._drawn.stale:
            snapshot, last = self._answered
            snapshot = replace(snapshot, battery_quarters=self.battery_quarters)
            self._draw(_Drawn(snapshot, last, stale=True))

    def _draw(self, new: _Drawn) -> None:
        notice = {"notice": new.notice} if new.notice else {}
        self._add(render(new.snapshot, new.at.time(), self._scene(), stale=new.stale, **notice))
        self._drawn = new

    def _add(self, picture: bytes) -> None:
        # The firmware clears out old pictures by the first 13 characters, and cuts names at 31.
        self._pictures[f"fox-dash-panel-{secrets.token_hex(6)}"] = picture
        while len(self._pictures) > KEEP_PICTURES:
            self._pictures.popitem(last=False)
