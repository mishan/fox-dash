import io
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image

TOKEN = "made-up-token-5f1c"  # noqa: S105
NOW = datetime(2026, 12, 29, 15, 45, tzinfo=UTC)  # 7:45 AM in the fake's time zone

# Every request the design allows, by name
ALLOWED = {
    "config": r"GET /api/config",
    "state": r"GET /api/states/[a-z_]+\.[a-z0-9_]+",
    "history": r"GET /api/history/period/[^/?]+",
    "forecast": r"POST /api/services/weather/get_forecasts",
}

CONFIG = """
title = "Fox Den"
[home_assistant]
url = "{url}"
token_file = "token"
[room]
temperature = ["sensor.room", "sensor.spare"]
humidity = ["sensor.humidity"]
co2 = ["sensor.co2", {{ entity = "sensor.eco2", estimated = true }}]
[outside]
temperature = ["sensor.garden"]
weather = "weather.home"
[[tile]]
entity = "light.lamp"
name = "Lamp"
icon = "lamp"
[[tile]]
entity = "cover.blinds"
name = "Blinds"
icon = "blinds"
"""


class FakeHomeAssistant:
    def __init__(self) -> None:
        self.states: dict[str, Any] = {
            "sensor.room": {"state": "70.2"},
            "sensor.spare": {"state": "50"},
            "sensor.humidity": {"state": "41.3"},
            "sensor.co2": {"state": "655"},
            "sensor.eco2": {"state": "900"},
            "sensor.garden": {"state": "46.4"},
            "weather.home": {"state": "rainy", "attributes": {"temperature": 48}},
            "light.lamp": {"state": "on", "attributes": {"brightness": 153}},
            "cover.blinds": {"state": "open"},
        }
        self.history: Any = [
            [
                {"last_changed": (NOW - timedelta(days=1)).isoformat(), "state": "66"},
                {"last_changed": (NOW - timedelta(hours=9)).isoformat(), "state": "unavailable"},
                {"last_changed": (NOW - timedelta(hours=6)).isoformat(), "state": "72"},
            ]
        ]
        hours = [NOW.replace(minute=0) + timedelta(hours=h) for h in range(24)]
        rows = [
            {
                "datetime": time.isoformat(),
                "condition": "rainy" if time.hour < 23 and time.day == 29 else "cloudy",
                "temperature": 40 + i,
            }
            for i, time in enumerate(hours)
        ]
        self.forecast: Any = {"service_response": {"weather.home": {"forecast": rows}}}
        self.time_zone: Any = "America/Los_Angeles"
        self.broken: dict[str, Callable[[web.Request], Awaitable[web.StreamResponse]]] = {}
        self.requests: list[str] = []
        self.seen: set[str] = set()
        self.server = TestServer(self._app())

    def _app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._answer)
        return app

    async def _answer(self, request: web.Request) -> web.StreamResponse:
        line = f"{request.method} {request.path}"
        self.requests.append(line)
        kind = next((k for k, allowed in ALLOWED.items() if re.fullmatch(allowed, line)), None)
        if kind is None:
            return web.Response(status=500)
        self.seen.add(kind)
        if kind in self.broken:
            return await self.broken[kind](request)
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return web.Response(status=401)
        if kind == "state":
            state = self.states.get(request.path.rsplit("/", 1)[1])
            return web.json_response(state, status=200 if state is not None else 404)
        # Home Assistant answers 400 without these.
        body = await request.json() if kind == "forecast" else None
        if kind == "forecast" and (
            "return_response" not in request.query
            or body != {"entity_id": "weather.home", "type": "hourly"}
        ):
            return web.Response(status=400)
        if kind == "history" and request.query.get("filter_entity_id") != "sensor.room":
            return web.Response(status=400)
        answers = {
            "config": {"time_zone": self.time_zone},
            "history": self.history,
            "forecast": self.forecast,
        }
        return web.json_response(answers[kind])

    def count(self, kind: str) -> int:
        return sum(bool(re.fullmatch(ALLOWED[kind], line)) for line in self.requests)

    def assert_nothing_else_was_asked(self) -> None:
        allowed = "|".join(ALLOWED.values())
        assert [line for line in self.requests if not re.fullmatch(allowed, line)] == []


@pytest.fixture
async def fake_ha() -> AsyncIterator[FakeHomeAssistant]:
    fake = FakeHomeAssistant()
    await fake.server.start_server()
    yield fake
    await fake.server.close()
    fake.assert_nothing_else_was_asked()


@pytest.fixture
def config_file(fake_ha: FakeHomeAssistant, tmp_path: Path) -> Path:
    (tmp_path / "token").write_text(TOKEN + "\n")
    file = tmp_path / "config.toml"
    file.write_text(CONFIG.format(url=fake_ha.server.make_url("")))
    return file


def add_black_scene(config_file: Path, first: str, last: str) -> None:
    config_file.with_name("black.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><rect width="999" height="999"/></svg>'
    )
    scene = f'\n[[art.scene]]\nfile = "black.svg"\nfrom = "{first}"\nto = "{last}"\n'
    config_file.write_text(config_file.read_text() + scene)


def has_black_scene(picture: bytes) -> bool:
    box = Image.open(io.BytesIO(picture)).convert("L").crop((240, 70, 540, 300))
    return box.getextrema() == (0, 0)
