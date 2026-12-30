import io
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image, ImageChops

from fox_dash import demo
from fox_dash import server as server_module
from fox_dash.art import Art
from fox_dash.config import ArtConfig, Config
from fox_dash.panel import Panel
from fox_dash.server import Server
from fox_dash.snapshot import Snapshot
from fox_dash.source import Source
from tests.kit import HOST, MAC, Kit, running_kit

pytestmark = pytest.mark.simulator


class MadeUpRoom(Source):
    def __init__(self) -> None:
        self.zone = UTC
        self.snapshot = demo.SNAPSHOT

    async def read(self, now: datetime) -> Snapshot:
        return self.snapshot


class Home:
    """The server the kit talks to, which can be stopped and started again."""

    def __init__(self) -> None:
        self.room = MadeUpRoom()
        self.kit: dict[str, Any] = {"mac": MAC, "power": "plugged"}
        self.key = "k" * 32
        self.requests: list[str] = []
        self.port: int | None = None
        self.redraw_after_display = False

    async def start(self) -> None:
        ha: dict[str, Any] = {"url": "http://ha.example", "token_file": "token"}
        config = Config.model_validate({"title": "", "home_assistant": ha, "kit": self.kit})
        self.panel = Panel("", Art(Path(), ArtConfig()).scene)
        self.server = Server(config, self.key, self.room, self.panel)
        app = self.server.app()

        @web.middleware
        async def watch(request: web.Request, handler: Any) -> web.StreamResponse:
            return await self._watch(request, handler)

        app.middlewares.append(watch)
        self._running = TestServer(app, host="127.0.0.1", port=self.port)
        await self._running.start_server()
        self.port = self._running.port

    async def stop(self) -> None:
        await self._running.close()

    async def change(self, **change: Any) -> None:
        self.room.snapshot = replace(self.room.snapshot, **change)
        await self.server.read(datetime.now(UTC))

    async def _watch(self, request: web.Request, handler: Any) -> web.StreamResponse:
        self.requests.append(request.path.split("/")[-1].split("-")[0])
        response: web.StreamResponse = await handler(request)
        if self.redraw_after_display and request.path == "/api/display":
            for inside in range(10):
                await self.change(inside=inside)
        return response

    async def is_shown_on(self, kit: Kit) -> bool:
        picture = Image.open(io.BytesIO(self.panel.picture))
        return ImageChops.logical_xor(picture, await kit.screen()).getbbox() is None


@pytest.fixture
async def home(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Home]:
    # Only change() reads the room, however long the simulator takes.
    monkeypatch.setattr(server_module, "POLL_SECONDS", 3600)
    home = Home()
    await home.start()
    yield home
    await home.stop()


@pytest.fixture
async def kit(home: Home, tmp_path: Path) -> AsyncIterator[Kit]:
    async with running_kit(tmp_path) as kit:
        await kit.set_up(f"http://{HOST}:{home.port}")
        assert home.requests == ["setup", "display", "fox"]
        assert await home.is_shown_on(kit)
        # The first check-in told the server about the battery, which is on the picture.
        await home.change()
        await kit.wake()
        assert await home.is_shown_on(kit)
        home.requests.clear()
        yield kit


async def test_kit_draws_only_what_is_new(home: Home, kit: Kit) -> None:
    refreshes = (await kit.status())["display_refreshes"]
    await kit.wake()
    assert home.requests == ["display"]
    status = await kit.status()
    assert status["display_refreshes"] == refreshes
    assert status["wake_at_s"] - status["sim_time_s"] == pytest.approx(30, abs=1)

    await home.change(inside=71)
    await kit.wake()
    assert home.requests == ["display", "display", "fox"]
    assert await home.is_shown_on(kit)


async def test_button_brings_the_same_picture_back(home: Home, kit: Kit) -> None:
    await kit.press()
    assert home.requests == ["display", "fox"]
    assert await home.is_shown_on(kit)


async def test_picture_that_changes_between_the_two_requests(home: Home, kit: Kit) -> None:
    await home.change(inside=71)
    home.redraw_after_display = True
    await kit.wake()
    assert home.requests == ["display", "fox"]
    assert await home.is_shown_on(kit)


async def test_server_that_goes_away_and_comes_back(home: Home, kit: Kit) -> None:
    before = await kit.screen()
    await home.stop()
    for _ in range(2):
        await kit.wake()
    assert ImageChops.logical_xor(before, await kit.screen()).getbbox() is None
    await home.start()
    await home.change(inside=71)
    await kit.wake()
    assert await home.is_shown_on(kit)


async def test_unknown_kit_says_what_to_configure(home: Home, tmp_path: Path) -> None:
    async def restart() -> None:
        await home.stop()
        await home.start()

    home.kit = {"power": "plugged"}
    await restart()
    async with running_kit(tmp_path) as kit:
        await kit.set_up(f"http://{HOST}:{home.port}")
        assert home.requests == ["setup"]
        assert not await home.is_shown_on(kit)
        assert (await kit.screen()).convert("L").getextrema() == (0, 255)
        home.kit = {"power": "plugged", "mac": MAC}
        await restart()
        await kit.press()
        assert await home.is_shown_on(kit)


async def test_kit_with_an_old_key_starts_afresh(home: Home, kit: Kit) -> None:
    await home.stop()
    home.key = "n" * 32
    await home.start()
    await kit.wake_into_portal()
    await kit.set_up(f"http://{HOST}:{home.port}")
    assert home.requests == ["display", "setup", "display", "fox"]
    assert await home.is_shown_on(kit)
