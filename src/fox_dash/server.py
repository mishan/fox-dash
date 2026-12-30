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
        app.router.add_get("/api/display", self._display)
        app.router.add_get("/image/{name}", self._image)
        app.router.add_post("/api/log", self._log)
        app.cleanup_ctx.append(self._keep_reading)
        return app

    async def read(self, now: datetime) -> float:
        """Reads Home Assistant once. Returns the seconds to wait before the next read."""
        wait, reason, problem = POLL_SECONDS, "", ""
        try:
            snapshot = await self._source.read(now)
            self._panel.answered(snapshot, now.astimezone(self._source.zone))
        except TokenRefusedError as e:
            wait, reason = REFUSED_SECONDS, str(e)
            problem = reason
        except HomeAssistantError as e:
            reason = "Waiting for Home Assistant"
            problem = f"Home Assistant isn't answering: {e}"
        if reason:
            if reason != self._reason:
                log.warning("%s", problem)
            self._panel.unanswered(reason, now.astimezone(self._source.zone))
        elif self._reason:
            log.info("Home Assistant is answering again")
        self._reason = reason
        return wait

    async def _keep_reading(self, _app: web.Application) -> AsyncIterator[None]:
        # Once before the first request, so that a restart doesn't show a waiting picture.
        wait = await self.read(datetime.now(UTC))

        async def loop(wait: float) -> None:
            while True:
                await asyncio.sleep(wait)
                try:
                    wait = await self.read(datetime.now(UTC))
                except Exception:
                    log.exception("couldn't draw the picture")
                    wait = POLL_SECONDS

        task = asyncio.create_task(loop(wait))
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def _is_the_kit(self, request: web.Request) -> bool:
        mac = self._config.kit.mac
        return mac is not None and request.headers.get("ID", "").upper() == mac

    def _check(self, request: web.Request) -> None:
        token = request.headers.get("Access-Token", "")
        if not self._is_the_kit(request):
            raise web.HTTPForbidden
        if not hmac.compare_digest(token.encode(), self._key.encode()):
            log.warning(
                "the kit has an old key: hold its button for 15 seconds, and set it up again"
            )
            raise web.HTTPUnauthorized

    async def _setup(self, request: web.Request) -> web.Response:
        if not self._is_the_kit(request):
            mac = request.headers.get("ID", "")[:17]
            log.warning("a kit that isn't kit.mac in the config asked to be set up: %r", mac)
            return web.json_response(
                {"status": 404, "message": f'Put mac = "{mac}" under [kit] in the config'}
            )
        return web.json_response(
            {
                "status": 200,
                "api_key": self._key,
                "friendly_id": "FOXDASH",
                "message": "Hello from fox-dash",
            }
        )

    async def _display(self, request: web.Request) -> web.Response:
        self._check(request)
        volts = number(request.headers.get("Battery-Voltage"), 2.5, 5)
        usb = {"true": True, "false": False}.get(request.headers.get("USB-Connected", ""))
        self._cadence.note(volts, usb)
        if volts is not None:
            self._panel.battery_quarters = quarters(self._panel.battery_quarters, volts)
        # A button press, a restart or an error has drawn over the picture.
        covered = request.headers.get("Update-Source") != "timer" or request.headers.get(
            "Refresh-Rate"
        ) != str(self._seconds_sent)
        if covered:
            self._panel.rename()
        self._seconds_sent = self._cadence.seconds
        name = self._panel.name
        return web.json_response(
            {
                "status": 0,
                "image_url": f"{request.scheme}://{request.host}/image/{name}",
                "filename": name,
                "refresh_rate": self._seconds_sent,
                # A full refresh: a light one would leave what covered the picture showing through.
                "maximum_compatibility": covered,
                "update_firmware": False,
                "reset_firmware": False,
            }
        )

    async def _image(self, request: web.Request) -> web.Response:
        self._check(request)
        picture = self._panel.picture(request.match_info["name"])
        return web.Response(body=picture, content_type="image/png")

    async def _log(self, request: web.Request) -> web.Response:
        self._check(request)
        try:
            body: Any = json.loads(await request.read())
        except ValueError:
            raise web.HTTPBadRequest from None
        lines = body.get("logs") if isinstance(body, dict) else None
        for line in (lines if isinstance(lines, list) else [])[:LOG_LINES]:
            message = line.get("message") if isinstance(line, dict) else line
            log.info("the kit says: %.300r", message)
        return web.Response(status=204)
