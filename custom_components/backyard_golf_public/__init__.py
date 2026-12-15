"""Serve the Backyard Golf add-on's guest page on Home Assistant's own address.

Guests open https://<your-home-assistant>/golftournament/ without a Home
Assistant login. Every request is passed on to the add-on, which decides what
a guest may do: joining needs the join code from the QR code (it changes every
24 hours), entering putts needs a joined phone, and host controls need the
host PIN. Nothing else in Home Assistant becomes reachable through this path.

configuration.yaml:

    backyard_golf_public:
      # all optional
      path: golftournament
      addon_url: http://local-backyard-golf:8099
"""

from __future__ import annotations

import asyncio
import logging
import os

import aiohttp
import voluptuous as vol
from aiohttp import WSMsgType, web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

DOMAIN = "backyard_golf_public"
ADDON_SLUG = "backyard_golf"
ADDON_PORT = 8099

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Optional("path", default="golftournament"): cv.string,
                vol.Optional("addon_url"): cv.url,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)

# Headers that must not be copied between the two connections.
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailers", "transfer-encoding", "upgrade", "host", "content-length",
    "content-encoding", "authorization", "cookie",
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    conf = config.get(DOMAIN)
    if conf is None:
        return True
    path = "/" + conf["path"].strip("/")
    target = conf.get("addon_url") or await _find_addon(hass)
    _LOGGER.info("Serving Backyard Golf at %s/ from %s", path, target)
    hass.http.register_view(RedirectView(path))
    hass.http.register_view(GolfProxyView(hass, path, target.rstrip("/")))
    return True


async def _find_addon(hass: HomeAssistant) -> str:
    """Ask the Supervisor for the add-on's hostname (it depends on the repository)."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if token:
        host = os.environ.get("SUPERVISOR", "supervisor")
        try:
            session = async_get_clientsession(hass)
            async with session.get(f"http://{host}/addons",
                                   headers={"Authorization": f"Bearer {token}"},
                                   timeout=aiohttp.ClientTimeout(total=10)) as resp:
                data = await resp.json()
            for addon in data.get("data", {}).get("addons", []):
                slug = addon.get("slug", "")
                if slug == ADDON_SLUG or slug.endswith("_" + ADDON_SLUG):
                    return f"http://{slug.replace('_', '-')}:{ADDON_PORT}"
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOGGER.warning("Could not look up the Backyard Golf add-on: %s", err)
    return f"http://local-backyard-golf:{ADDON_PORT}"


class RedirectView(HomeAssistantView):
    requires_auth = False

    def __init__(self, path: str) -> None:
        self.url = path
        self.name = f"{DOMAIN}:redirect"

    async def get(self, request: web.Request) -> web.Response:
        raise web.HTTPFound(request.path + "/" + (f"?{request.query_string}"
                                                   if request.query_string else ""))


class GolfProxyView(HomeAssistantView):
    """Pass requests under /<path>/ to the add-on (HTTP and the live WebSocket)."""

    requires_auth = False
    cors_allowed = False

    def __init__(self, hass: HomeAssistant, path: str, target: str) -> None:
        self.url = path + "/{tail:.*}"
        self.name = f"{DOMAIN}:proxy"
        self.hass = hass
        self.target = target

    def _headers(self, request: web.Request) -> dict[str, str]:
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
        forwarded = request.headers.get("X-Forwarded-For")
        headers["X-Forwarded-For"] = (f"{forwarded}, {request.remote}" if forwarded
                                      else str(request.remote))
        headers["X-Forwarded-Proto"] = request.scheme
        return headers

    async def _proxy(self, request: web.Request, tail: str) -> web.StreamResponse:
        if ".." in tail.split("/"):
            raise web.HTTPNotFound()
        url = f"{self.target}/{tail}"
        if tail == "ws" and request.headers.get("Upgrade", "").lower() == "websocket":
            return await self._websocket(request, url)
        session = async_get_clientsession(self.hass)
        try:
            async with session.request(
                request.method, url, params=request.query, headers=self._headers(request),
                data=await request.read() if request.can_read_body else None,
                allow_redirects=False, timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                body = await resp.read()
                headers = {k: v for k, v in resp.headers.items()
                           if k.lower() not in HOP_BY_HOP and k.lower() != "set-cookie"}
                return web.Response(status=resp.status, body=body, headers=headers)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.debug("Backyard Golf add-on not reachable: %s", err)
            return web.Response(status=502, text="The Backyard Golf add-on is not running.")

    async def _websocket(self, request: web.Request, url: str) -> web.WebSocketResponse:
        ws_client = web.WebSocketResponse(heartbeat=25)
        await ws_client.prepare(request)
        session = async_get_clientsession(self.hass)
        try:
            async with session.ws_connect(url.replace("http", "ws", 1),
                                          headers=self._headers(request),
                                          heartbeat=25) as ws_addon:
                async def pump(src, dst) -> None:
                    async for msg in src:
                        if msg.type == WSMsgType.TEXT:
                            await dst.send_str(msg.data)
                        elif msg.type == WSMsgType.BINARY:
                            await dst.send_bytes(msg.data)
                        else:
                            break

                tasks = [asyncio.create_task(pump(ws_addon, ws_client)),
                         asyncio.create_task(pump(ws_client, ws_addon))]
                _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.debug("WebSocket to the add-on failed: %s", err)
        finally:
            await ws_client.close()
        return ws_client

    async def get(self, request: web.Request, tail: str = "") -> web.StreamResponse:
        return await self._proxy(request, tail)

    async def post(self, request: web.Request, tail: str = "") -> web.StreamResponse:
        return await self._proxy(request, tail)
