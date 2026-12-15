"""Small Home Assistant REST client.

Inside the add-on it talks to Core through the Supervisor proxy using
SUPERVISOR_TOKEN. For development outside Home Assistant set HA_URL and
HA_TOKEN (a long-lived access token). With neither, every call is a logged
no-op so the game still runs.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import aiohttp

_LOG = logging.getLogger(__name__)

LIGHT_DOMAINS = ("light", "switch", "input_boolean")


class HomeAssistant:
    def __init__(self) -> None:
        sup = os.environ.get("SUPERVISOR_TOKEN")
        if sup:
            self.base = "http://supervisor/core/api"
            self.token = sup
        else:
            self.base = (os.environ.get("HA_URL", "").rstrip("/") + "/api") if os.environ.get(
                "HA_URL") else ""
            self.token = os.environ.get("HA_TOKEN", "")
        self.supervisor = bool(sup)
        self._session: aiohttp.ClientSession | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.base and self.token)

    async def _sess(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=aiohttp.ClientTimeout(total=15),
            )
        return self._session

    async def close(self) -> None:
        if self._session:
            await self._session.close()

    async def _req(self, method: str, path: str, json: Any = None) -> Any:
        if not self.enabled:
            _LOG.debug("HA disabled: %s %s %s", method, path, json)
            return None
        sess = await self._sess()
        async with sess.request(method, self.base + path, json=json) as resp:
            if resp.status >= 400:
                text = await resp.text()
                raise HAError(f"{method} {path} -> {resp.status}: {text[:200]}")
            if resp.content_type == "application/json":
                return await resp.json()
            return await resp.text()

    # --------------------------------------------------------------- reading
    async def states(self) -> list[dict[str, Any]]:
        return await self._req("GET", "/states") or []

    async def entity_choices(self) -> dict[str, list[dict[str, str]]]:
        """Entities for the settings dropdowns, grouped by what they're for."""
        out: dict[str, list[dict[str, str]]] = {"lights": [], "media_players": [], "tts": []}
        for st in await self.states():
            eid = st.get("entity_id", "")
            domain = eid.split(".", 1)[0]
            item = {"entity_id": eid,
                    "name": st.get("attributes", {}).get("friendly_name") or eid}
            if domain in LIGHT_DOMAINS:
                out["lights"].append(item)
            elif domain == "media_player":
                out["media_players"].append(item)
            elif domain == "tts":
                out["tts"].append(item)
        for items in out.values():
            items.sort(key=lambda i: i["name"].lower())
        return out

    async def external_url(self) -> str:
        """Home Assistant's public address (Settings → System → Network)."""
        try:
            cfg = await self._req("GET", "/config") or {}
        except (HAError, aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOG.debug("Could not read config: %s", err)
            return ""
        return str(cfg.get("external_url") or "")

    # --------------------------------------------------------------- writing
    async def call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        await self._req("POST", f"/services/{domain}/{service}", data)

    async def set_state(self, entity_id: str, state: Any, attrs: dict[str, Any]) -> None:
        await self._req("POST", f"/states/{entity_id}",
                        {"state": str(state)[:255], "attributes": attrs})

    async def switch(self, on: list[str], off: list[str]) -> None:
        """Turn one set of lights/switches on and another off."""
        tasks = []
        if off:
            tasks.append(self.call("homeassistant", "turn_off", {"entity_id": off}))
        if on:
            tasks.append(self.call("homeassistant", "turn_on", {"entity_id": on}))
        for res in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(res, Exception):
                _LOG.warning("Light switch failed: %s", res)

    async def speak(self, tts_entity: str, media_player: str, message: str,
                    language: str = "") -> None:
        if not (tts_entity and media_player and message):
            return
        data: dict[str, Any] = {
            "entity_id": tts_entity,
            "media_player_entity_id": media_player,
            "message": message,
            "cache": True,
        }
        if language:
            data["language"] = language
        await self.call("tts", "speak", data)

    # ------------------------------------------------------------- supervisor
    async def host_port(self) -> int | None:
        """The host port mapped to our web server (users can change it)."""
        if not self.supervisor:
            return None
        sess = await self._sess()
        try:
            async with sess.get("http://supervisor/addons/self/info") as resp:
                body = await resp.json()
            port = (body.get("data", {}).get("network") or {}).get("8099/tcp")
            return int(port) if port else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError) as err:
            _LOG.debug("addons/self/info failed: %s", err)
            return None

    async def host_ips(self) -> list[str]:
        """IPv4 addresses of the host, to build a join link guests can open."""
        if not self.supervisor:
            return []
        sess = await self._sess()
        try:
            async with sess.get("http://supervisor/network/info") as resp:
                body = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOG.debug("network/info failed: %s", err)
            return []
        ips = []
        for iface in body.get("data", {}).get("interfaces", []):
            if not iface.get("connected"):
                continue
            for addr in (iface.get("ipv4") or {}).get("address", []) or []:
                ips.append(addr.split("/", 1)[0])
        return ips


class HAError(Exception):
    pass
