"""The only code that talks to Home Assistant. Every request it can make is here, and none
changes anything."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

import aiohttp
from pydantic import SecretStr

TIMEOUT = aiohttp.ClientTimeout(total=10)


class HomeAssistantError(Exception):
    """No usable answer from Home Assistant."""


class NotFoundError(HomeAssistantError):
    pass


class TokenRefusedError(HomeAssistantError):
    """Asking again soon could get this address banned."""


class HomeAssistant:
    def __init__(self, session: aiohttp.ClientSession, url: str, token: SecretStr) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._token = token

    async def time_zone(self) -> str:
        answer = await self._ask("GET", "/api/config")
        zone = answer.get("time_zone") if isinstance(answer, dict) else None
        if not isinstance(zone, str):
            raise HomeAssistantError("the answer has no time zone")
        return zone

    async def state(self, entity: str) -> Any:
        """The entity's state object, or None if there is no such entity."""
        try:
            return await self._ask("GET", f"/api/states/{entity}")
        except NotFoundError:
            return None

    async def history(self, entity: str, start: datetime) -> Any:
        return await self._ask(
            "GET",
            f"/api/history/period/{start.isoformat()}",
            {"filter_entity_id": entity, "minimal_response": "1", "no_attributes": "1"},
        )

    async def hourly_forecast(self, entity: str) -> Any:
        return await self._ask(
            "POST",
            "/api/services/weather/get_forecasts",
            {"return_response": "1"},
            {"entity_id": entity, "type": "hourly"},
        )

    async def _ask(
        self,
        method: str,
        path: str,
        query: Mapping[str, str] | None = None,
        body: Mapping[str, str] | None = None,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        try:
            async with self._session.request(
                method,
                self._url + path,
                params=query,
                json=body,
                headers=headers,
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    raise TokenRefusedError("Home Assistant refused the token")
                if response.status == 404:
                    raise NotFoundError(f"{path} answered 404")
                if response.status != 200:
                    raise HomeAssistantError(f"{path} answered {response.status}")
                return await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            # The original can hold the request, and so the token.
            raise HomeAssistantError(f"{path}: {type(e).__name__}") from None
