"""What the kit's battery voltage says: how full it is, and whether it seems to be charging."""

from collections import deque

from fox_dash.config import Kit

PLUGGED_ABOVE_VOLTS = 4.15
BATTERY_BELOW_VOLTS = 4.0
TREND_VOLTS = 0.03  # more than the reading wobbles by
QUARTERS = (3.6, 3.75, 3.85, 4.0)
QUARTERS_GAP = 0.02


def quarters(shown: int | None, volts: float) -> int:
    level = sum(volts >= mark for mark in QUARTERS)
    if shown is not None and level != shown:
        nearest = QUARTERS[max(level, shown) - 1]
        if abs(level - shown) == 1 and abs(volts - nearest) < QUARTERS_GAP:
            return shown
    return level


class Cadence:
    """How long the kit sleeps. It doesn't say whether it is on USB power, so that is a guess."""

    def __init__(self, kit: Kit) -> None:
        self._kit = kit
        self._plugged = kit.power == "plugged"
        self._recent: deque[float] = deque(maxlen=6)

    @property
    def seconds(self) -> int:
        return self._kit.plugged_seconds if self._plugged else self._kit.battery_seconds

    def note(self, volts: float | None, usb: bool | None) -> None:
        if self._kit.power != "auto":
            return
        if usb is not None:
            self._plugged = usb
        elif volts is not None:
            self._recent.append(volts)
            change = volts - self._recent[0]
            if change >= TREND_VOLTS:
                self._plugged = True
            elif change <= -TREND_VOLTS:
                self._plugged = False
            elif volts >= PLUGGED_ABOVE_VOLTS:
                self._plugged = True
            elif volts <= BATTERY_BELOW_VOLTS:
                self._plugged = False
