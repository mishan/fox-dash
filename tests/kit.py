"""The kit's released firmware, running in TRMNL's simulator."""

import asyncio
import io
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp.test_utils import unused_port
from PIL import Image

MAC = "7C:DF:A1:12:34:56"
HOST = "10.0.2.2"  # this machine, as the kit sees it


class Kit:
    def __init__(self, session: aiohttp.ClientSession, control: str) -> None:
        self._session = session
        self._control = control

    async def _post(self, path: str, body: Any = None) -> Any:
        async with self._session.post(self._control + path, json=body or {}) as response:
            text = await response.text()
            assert response.ok, f"{path}: {text}"
            return await response.json()

    async def status(self) -> Any:
        async with self._session.get(self._control + "/status") as response:
            return await response.json()

    async def wait(self, **conditions: Any) -> None:
        await self._post("/wait", {"timeout_s": 60, **conditions})

    async def set_up(self, server: str) -> None:
        await self.wait(portal=True)
        portal = (await self.status())["portal_url"].rstrip("/")
        body = {"ssid": "TRMNL-Sim", "pswd": "password", "server": server}
        async with self._session.post(portal + "/connect", json=body) as response:
            assert response.ok
        await self.asleep()

    async def asleep(self) -> None:
        await self.wait(state="deep_sleep", display_idle=True)

    async def wake(self) -> None:
        await self._post("/wake")
        await self.wait(state="running")
        await self.asleep()

    async def wake_into_portal(self) -> None:
        await self._post("/wake")
        await self.wait(portal=True)

    async def press(self) -> None:
        await self._post("/press", {"ms": 200})
        await self.wait(state="running")
        await self.asleep()

    async def battery(self, volts: float) -> None:
        await self._post("/battery", {"mv": round(volts * 1000)})

    async def screen(self) -> Image.Image:
        async with self._session.get(self._control + "/screenshot") as response:
            return Image.open(io.BytesIO(await response.read())).convert("1")


@asynccontextmanager
async def running_kit(folder: Path) -> AsyncIterator[Kit]:
    parts = Path(os.environ["FOX_DASH_SIMULATOR"])
    control = f"127.0.0.1:{unused_port()}"
    with (folder / "simulator.log").open("wb") as output:
        process = await asyncio.create_subprocess_exec(
            next(parts.rglob("trmnl-sim")),
            next(parts.rglob("FW*.bin")),
            *("--headless", "--turbo", "--offline", "--erase", "--memcheck=halt"),
            *("--mac", MAC, "--control", control, "--portal-port", "0"),
            *("--flash", folder / "flash.bin"),
            stdout=output,
            stderr=output,
        )
        try:
            async with aiohttp.ClientSession() as session:
                kit = Kit(session, f"http://{control}")
                for _ in range(100):
                    try:
                        await kit.status()
                        break
                    except aiohttp.ClientError:
                        await asyncio.sleep(0.1)
                yield kit
        finally:
            if process.returncode is None:
                process.terminate()
            await process.wait()
