import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, unused_port
from yarl import URL

from fox_dash import panel as panel_module
from fox_dash import server as server_module
from fox_dash.art import Art
from fox_dash.config import ArtConfig, ConfigError, kit_key, load
from fox_dash.ha import HomeAssistant
from fox_dash.panel import Panel
from fox_dash.server import Server
from fox_dash.source import Source
from tests.conftest import NOW, TOKEN, FakeHomeAssistant, add_black_scene, has_black_scene

MAC = "AA:BB:CC:DD:EE:FF"
KIT_CONFIG = f'\n[kit]\nmac = "{MAC.lower()}"\npower = "plugged"\n'


@dataclass
class Setup:
    server: Server
    panel: Panel
    client: TestClient[web.Request, web.Application]
    key: str

    def headers(self, **changes: str) -> dict[str, str]:
        kit = {
            "ID": MAC,
            "Access-Token": self.key,
            "Update-Source": "timer",
            "Refresh-Rate": "30",
            "Battery-Voltage": "4.10",
        }
        return kit | {name.replace("_", "-"): value for name, value in changes.items()}

    async def display(self, **changes: str) -> Any:
        async with self.client.get("/api/display", headers=self.headers(**changes)) as response:
            assert response.status == 200
            return await response.json()

    async def image(self, name: str) -> bytes:
        async with self.client.get(f"/image/{self.server._proof(name)}/{name}") as response:
            assert (response.status, response.content_type) == (200, "image/png")
            return await response.read()


@pytest.fixture
async def setup(
    config_file: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> AsyncIterator[Setup]:
    monkeypatch.setattr(server_module, "POLL_SECONDS", 0.05)
    caplog.set_level(logging.DEBUG)
    config_file.write_text(config_file.read_text() + KIT_CONFIG)
    config, token = load(config_file)
    key = kit_key(config_file.with_name("kit-key"))
    async with aiohttp.ClientSession() as session:
        source = Source(config, HomeAssistant(session, str(config.home_assistant.url), token))
        panel = Panel(config.title, Art(Path(), ArtConfig()).scene)
        server = Server(config, key, source, panel)
        async with TestClient(TestServer(server.app())) as client:
            yield Setup(server, panel, client, key)
    logged = "".join(
        caplog.handler.format(record)
        for when in ("setup", "call")
        for record in caplog.get_records(when)
    )
    assert logged
    assert TOKEN not in logged
    assert key not in logged


async def test_kit_with_firmware_1_5_is_set_up_and_given_the_picture(setup: Setup) -> None:
    async def get(path: str, headers: dict[str, str]) -> Any:
        async with setup.client.get(path, headers=headers) as response:
            assert response.status == 200
            return await response.json()

    kit = {"ID": MAC, "FW-Version": "1.5.12"}
    key = (await get("/api/setup/", kit))["api_key"]
    kit |= {"Access-Token": key, "Refresh-Rate": "900", "Battery-Voltage": "4.10"}
    first = await get("/api/display", kit)
    # It sends nothing with this one.
    async with setup.client.get(URL(first["image_url"]).path) as response:
        assert await response.read() == setup.panel.picture
    again = await get("/api/display", kit | {"Refresh-Rate": str(first["refresh_rate"])})
    assert again["filename"] == first["filename"]


async def test_picture_needs_the_address_it_was_given_at(setup: Setup) -> None:
    url = URL((await setup.display())["image_url"])
    async with setup.client.get(url.with_name("other").path) as response:
        assert response.status == 403


async def test_kit_is_set_up_and_given_the_picture(setup: Setup) -> None:
    async with setup.client.get("/api/setup", headers={"ID": MAC}) as response:
        answer = await response.json()
    assert (answer["status"], answer["api_key"]) == (200, setup.key)
    assert answer["friendly_id"]
    display = await setup.display()
    # A string or a missing number would be read as 0.
    assert (display["status"], display["refresh_rate"]) == (0, 30)
    assert display["image_url"].startswith(f"http://127.0.0.1:{setup.client.port}/image/")
    assert display["image_url"].endswith(display["filename"])
    assert len(display["filename"]) <= 31
    picture = await setup.image(display["filename"])
    assert picture.startswith(b"\x89PNG")
    assert len(picture) < 90_000


@pytest.mark.parametrize(
    "headers",
    [{"ID": "AA:BB:CC:DD:EE:00"}, {"ID": ""}, {"Access-Token": "old"}, {"Access-Token": "\xff"}],
)
async def test_anyone_else_is_told_nothing(
    setup: Setup, caplog: pytest.LogCaptureFixture, headers: dict[str, str]
) -> None:
    async with setup.client.post("/api/log", headers=setup.headers() | headers) as response:
        assert response.status in (401, 403)
        assert setup.panel.name not in await response.text()
    if "ID" in headers:
        assert any(
            "isn't kit.mac" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )


@pytest.mark.parametrize("token", ["old", "\xff"])
async def test_kit_with_another_key_is_told_only_to_reset(setup: Setup, token: str) -> None:
    assert await setup.display(Access_Token=token) == {"status": 0, "reset_firmware": True}


@pytest.mark.parametrize(
    "headers",
    [
        {"ID": "AA:BB:CC:DD:EE:00", "Access-Token": "old"},
        {"ID": "", "Access-Token": "old"},
        {"Access-Token": ""},
    ],
)
async def test_stranger_or_kit_without_a_key_is_not_told_to_reset(
    setup: Setup, headers: dict[str, str]
) -> None:
    headers = setup.headers() | headers
    async with setup.client.get("/api/display", headers=headers) as response:
        assert response.status in (401, 403)


async def test_unknown_kit_gets_its_address_back_but_no_key(setup: Setup) -> None:
    async with setup.client.get("/api/setup", headers={"ID": "AA:BB:CC:DD:EE:00"}) as response:
        answer = await response.json()
    assert (response.status, answer["status"]) == (200, 404)
    assert "AA:BB:CC:DD:EE:00" in answer["message"]
    assert setup.key not in str(answer)


async def test_picture_is_renamed_only_when_something_covered_it(setup: Setup) -> None:
    await setup.display()  # reports the battery
    await asyncio.sleep(0.3)
    first = (await setup.display())["filename"]
    again = await setup.display()
    assert (again["filename"], again["maximum_compatibility"]) == (first, False)
    picture = await setup.image(first)
    names = {first}
    for covered in ({"Update_Source": "EXT0"}, {"Refresh_Rate": "300"}):
        answer = await setup.display(**covered)
        assert answer["maximum_compatibility"] is True
        name = answer["filename"]
        assert name not in names
        assert await setup.image(name) == picture
        names.add(name)


async def test_any_name_gets_the_current_picture(setup: Setup) -> None:
    assert await setup.image("fox-dash-panel-gone") == setup.panel.picture


async def test_battery_is_on_the_picture(setup: Setup) -> None:
    before = setup.panel.picture
    await setup.display(Battery_Voltage="3.80")
    await asyncio.sleep(0.3)
    assert setup.panel.picture != before


async def test_error_the_kit_reports_gets_the_picture_drawn_again(setup: Setup) -> None:
    await setup.display()
    await asyncio.sleep(0.3)
    name = (await setup.display())["filename"]
    async with setup.client.post("/api/log", data=b"{}", headers=setup.headers()):
        pass
    answer = await setup.display()
    assert answer["filename"] != name
    assert answer["maximum_compatibility"] is True


async def test_room_change_reaches_the_kit(setup: Setup, fake_ha: FakeHomeAssistant) -> None:
    before = await setup.image((await setup.display())["filename"])
    fake_ha.states["cover.blinds"] = {"state": "closed"}
    await asyncio.sleep(0.3)
    assert await setup.image((await setup.display())["filename"]) != before


async def refuse(request: web.Request) -> web.Response:
    return web.Response(status=401)


async def break_down(request: web.Request) -> web.Response:
    return web.Response(status=500)


@pytest.fixture
def broken_at_start(request: pytest.FixtureRequest, fake_ha: FakeHomeAssistant) -> None:
    fake_ha.broken["config"] = request.param


@pytest.mark.parametrize("broken_at_start", [break_down], indirect=True)
@pytest.mark.usefixtures("broken_at_start")
async def test_starts_without_home_assistant_and_shows_the_room_once_it_answers(
    fake_ha: FakeHomeAssistant, setup: Setup
) -> None:
    waiting = await setup.image((await setup.display())["filename"])
    assert waiting.startswith(b"\x89PNG")
    fake_ha.broken.clear()
    await asyncio.sleep(0.3)
    assert fake_ha.count("state") > 0
    assert await setup.image((await setup.display())["filename"]) != waiting


@pytest.mark.parametrize("broken_at_start", [refuse], indirect=True)
@pytest.mark.usefixtures("broken_at_start")
async def test_refused_token_is_not_tried_again_soon(
    fake_ha: FakeHomeAssistant, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    await asyncio.sleep(0.3)
    assert len(fake_ha.requests) == 1
    assert setup.panel.picture.startswith(b"\x89PNG")

    def fail(*args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError("can't draw")

    monkeypatch.setattr(panel_module, "render", fail)
    assert await setup.server.read(NOW) == 15 * 60


async def test_refused_token_is_left_alone_for_a_while(
    setup: Setup, fake_ha: FakeHomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    fake_ha.broken["config"] = refuse
    assert await setup.server.read(NOW) == 15 * 60
    await setup.server.read(NOW)
    assert caplog.text.count("Home Assistant refused the token: put a new one in token") == 1
    fake_ha.broken.clear()
    assert await setup.server.read(NOW) < 1
    assert "answering again" in caplog.text


async def test_keeps_going_after_a_picture_that_cannot_be_drawn(
    setup: Setup, fake_ha: FakeHomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = setup.panel.name

    def fail(*args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError("can't draw")

    with monkeypatch.context() as patch:
        patch.setattr(panel_module, "render", fail)
        fake_ha.states["light.lamp"] = {"state": "off"}
        await asyncio.sleep(0.3)
        assert setup.panel.name == before
        await setup.display()
    await asyncio.sleep(0.3)
    assert setup.panel.name != before


@pytest.mark.parametrize(
    ("body", "status", "logged"),
    [
        (b'{"logs": [{"message": "low\\nmemory"}]}', 204, r"the kit says: 'low\nmemory'"),
        (b'{"logs": "x"}', 204, ""),
        (b"[1]", 204, ""),
        (b"{", 400, ""),
        (b"\xff", 400, ""),
        (b"[" * 60_000, 400, ""),
        (b'{"logs": ["' + b"x" * 100_000 + b'"]}', 413, ""),
    ],
)
async def test_kit_log(
    setup: Setup, caplog: pytest.LogCaptureFixture, body: bytes, status: int, logged: str
) -> None:
    async with setup.client.post("/api/log", data=body, headers=setup.headers()) as response:
        assert response.status == status
    assert logged in caplog.text


async def test_command_serves_the_kit(config_file: Path) -> None:
    port = unused_port()
    config_file.write_text(config_file.read_text() + KIT_CONFIG + f"\n[server]\nport = {port}\n")
    add_black_scene(config_file, "01-01", "12-31")
    command = Path(sys.executable).with_name("fox-dash")
    process = await asyncio.create_subprocess_exec(command, "serve", config_file, stderr=-1)
    try:
        assert process.stderr is not None
        async with asyncio.timeout(15):
            while b"ready for the kit" not in await process.stderr.readline():
                assert process.returncode is None
        async with (
            aiohttp.ClientSession() as session,
            session.get(f"http://127.0.0.1:{port}/api/setup", headers={"ID": MAC}) as response,
        ):
            key = (await response.json())["api_key"]
            headers = {"ID": MAC, "Access-Token": key}
            display = f"http://127.0.0.1:{port}/api/display"
            async with session.get(display, headers=headers) as response:
                url = (await response.json())["image_url"]
            async with session.get(url) as image:
                assert has_black_scene(await image.read())
    finally:
        process.terminate()
        await process.wait()
    assert kit_key(config_file.parent / "secrets" / "kit-key") == key


def test_kit_key_is_private_kept_and_never_quietly_replaced(tmp_path: Path) -> None:
    file = tmp_path / "secrets" / "kit-key"
    key = kit_key(file)
    assert file.stat().st_mode & 0o077 == 0
    assert kit_key(file) == key
    file.write_text("")
    with pytest.raises(ConfigError, match="is damaged"):
        kit_key(file)
    assert file.read_text() == ""
