"""The TRMNL protocol, and the loop that keeps the picture up to date."""

import asyncio
import contextlib
import hmac
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from aiohttp import web

from fox_dash.cadence import Cadence, quarters
from fox_dash.config import Config
from fox_dash.ha import HomeAssistantError, TokenRefusedError
from fox_dash.panel import Panel
from fox_dash.source import Source, number

log = logging.getLogger(__name__)

POLL_SECONDS = 10
REFUSED_SECONDS = 15 * 60
LOG_LIMIT = 64 * 1024
LOG_LINES = 20


class Server:
    def __init__(self, config: Config, key: str, source: Source, panel: Panel) -> None:
        self._config = config
        self._key = key
        self._source = source
        self._panel = panel
        self._cadence = Cadence(config.kit)
        self._seconds_sent: int | None = None
        self._reason = ""  # why Home Assistant can't be read, if it can't

    def app(self) -> web.Application:
        app = web.Application(client_max_size=LOG_LIMIT)
        app.router.add_get("/api/setup", self._setup)
        app.router.add_get("/api/setup/", self._setup)  # firmware 1.5
        app.router.add_get("/api/display", self._display)
        app.router.add_get("/image/{proof}/{name}", self._image)
        app.router.add_post("/api/log", self._log)
        app.cleanup_ctx.append(self._keep_reading)
        return app

    async def read(self, now: datetime) -> float:
        """Reads Home Assistant once. Returns the seconds to wait before the next read."""
        wait, reason, problem = POLL_SECONDS, "", ""
        try:
            snapshot = await self._source.read(now)
        except TokenRefusedError as e:
            wait, reason = REFUSED_SECONDS, str(e)
            file = self._config.home_assistant.token_file
            problem = f"{e}: put a new one in {file}, and start the server again"
        except HomeAssistantError as e:
            reason = "Waiting for Home Assistant"
            problem = f"Home Assistant isn't answering: {e}"
        if reason and reason != self._reason:
            log.warning("%s", problem)
        elif self._reason and not reason:
            log.info("Home Assistant is answering again")
        self._reason = reason
        local = now.astimezone(self._source.zone)
        try:
            if reason:
                self._panel.unanswered(reason, local)
            else:
                self._panel.answered(snapshot, local)
        except Exception:
            log.exception("couldn't draw the picture")
        return wait

    async def _keep_reading(self, _app: web.Application) -> AsyncIterator[None]:
        # Once before the first request, so that a restart doesn't show a waiting picture.
        wait = await self.read(datetime.now(UTC))

        async def loop(wait: float) -> None:
            while True:
                await asyncio.sleep(wait)
                wait = await self.read(datetime.now(UTC))

        task = asyncio.create_task(loop(wait))
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def _is_the_kit(self, request: web.Request) -> bool:
        mac = request.headers.get("ID", "").upper()
        if self._config.kit.mac is not None and mac == self._config.kit.mac:
            return True
        log.warning("a kit that isn't kit.mac in the config called: %r", mac[:17])
        return False

    def _check(self, request: web.Request) -> None:
        if not self._is_the_kit(request):
            raise web.HTTPForbidden
        if not self._has_the_key(request):
            raise web.HTTPUnauthorized

    def _has_the_key(self, request: web.Request) -> bool:
        token = request.headers.get("Access-Token", "")
        return hmac.compare_digest(token.encode(), self._key.encode())

    async def _setup(self, request: web.Request) -> web.Response:
        if not self._is_the_kit(request):
            mac = request.headers.get("ID", "")[:17]
            return web.json_response(
                {"status": 404, "message": f'Put mac = "{mac}" under [kit] in the config'}
            )
        log.info("gave the kit (firmware %r) its key", request.headers.get("FW-Version", "")[:20])
        return web.json_response(
            {
                "status": 200,
                "api_key": self._key,
                "friendly_id": "FOXDASH",
                "message": "Hello from fox-dash",
            }
        )

    async def _display(self, request: web.Request) -> web.Response:
        has_another = request.headers.get("Access-Token") and not self._has_the_key(request)
        if self._is_the_kit(request) and has_another:
            # It asks for a key only when it has none, and a reset makes it forget.
            log.warning(
                "the kit (firmware %r) has another key: telling it to reset, so set it up again",
                request.headers.get("FW-Version", "")[:20],
            )
            return web.json_response({"status": 0, "reset_firmware": True})
        self._check(request)
        volts = number(request.headers.get("Battery-Voltage"), 2.5, 5)
        usb = {"true": True, "false": False}.get(request.headers.get("USB-Connected", ""))
        self._cadence.note(volts, usb)
        if volts is not None:
            self._panel.battery_quarters = quarters(self._panel.battery_quarters, volts)
        # A button press, a restart or an error has drawn over the picture. Firmware 1.5 doesn't say
        # why it woke, but forgets the picture's name when it has drawn over it.
        covered = request.headers.get("Update-Source", "timer") != "timer" or request.headers.get(
            "Refresh-Rate"
        ) != str(self._seconds_sent)
        if covered:
            self._panel.rename()
        self._seconds_sent = self._cadence.seconds
        name = self._panel.name
        return web.json_response(
            {
                "status": 0,
                "image_url": f"{request.scheme}://{request.host}/image/{self._proof(name)}/{name}",
                "filename": name,
                "refresh_rate": self._seconds_sent,
                # A full refresh: a light one would leave what covered the picture showing through.
                "maximum_compatibility": covered,
                "update_firmware": False,
                "reset_firmware": False,
            }
        )

    def _proof(self, name: str) -> str:
        """Shows that the address came from us: firmware 1.5 asks for the picture without its key."""
        return hmac.new(self._key.encode(), name.encode(), "sha256").hexdigest()[:32]

    async def _image(self, request: web.Request) -> web.Response:
        proof = self._proof(request.match_info["name"])
        if not hmac.compare_digest(request.match_info["proof"].encode(), proof.encode()):
            raise web.HTTPForbidden
        # Whatever its name: the picture may have changed since the kit was told, and a 404 would
        # put an error on the panel.
        return web.Response(body=self._panel.picture, content_type="image/png")

    async def _log(self, request: web.Request) -> web.Response:
        self._check(request)
        # The kit writes after an error, which it may have shown over the picture.
        self._seconds_sent = None
        try:
            body: Any = json.loads(await request.read())
        except (ValueError, RecursionError):
            raise web.HTTPBadRequest from None
        lines = body.get("logs") if isinstance(body, dict) else None
        for line in (lines if isinstance(lines, list) else [])[:LOG_LINES]:
            message = line.get("message") if isinstance(line, dict) else line
            log.info("the kit says: %.300r", message)
        return web.Response(status=204)
