"""Web server for the backyard putting competition add-on."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import segno
from aiohttp import WSMsgType, web

from .game import ORDER_MODES, Event, Game, GameError
from .ha import HAError, HomeAssistant
from .render import fmt_to_par, render_leaderboard
from .storage import Store

_LOG = logging.getLogger("backyard_golf")

STATIC = Path(__file__).parent / "static"
INGRESS_IP = "172.30.32.2"
SENSOR_PREFIX = "sensor.backyard_golf_"
WWW_DIR = Path(os.environ.get("WWW_DIR", "/homeassistant/www"))


def to_par_words(v: int) -> str:
    if v == 0:
        return "even par"
    return f"{abs(v)} {'under' if v < 0 else 'over'} par"


class SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def fill(template: str, **values: Any) -> str:
    try:
        return template.format_map(SafeDict(values)).strip()
    except (ValueError, IndexError):
        return template


class Server:
    def __init__(self, data_dir: str, options: dict[str, Any]) -> None:
        self.store = Store(data_dir)
        self.options = options
        self.ha = HomeAssistant()
        saved = self.store.load_game()
        self.game = Game(saved) if saved else Game()
        self.clients: set[web.WebSocketResponse] = set()
        self.effects: asyncio.Queue[Callable[[], Awaitable[None]]] = asyncio.Queue()
        self.image: bytes = b""
        self.image_version = 0
        self._publish_pending = False
        self.join_url = ""
        self.last_message = ""
        self.ha_error = ""

    # ------------------------------------------------------------ lifecycle
    async def startup(self, app: web.Application) -> None:
        app["tasks"] = [
            asyncio.create_task(self._effects_worker()),
            asyncio.create_task(self._republish_loop()),
        ]
        await self._discover_join_url()
        await self._render()
        self._schedule_publish()

    async def cleanup(self, app: web.Application) -> None:
        for t in app["tasks"]:
            t.cancel()
        for ws in list(self.clients):
            await ws.close()
        await self.ha.close()

    async def _discover_join_url(self) -> None:
        if self.store.settings.get("public_url"):
            self.join_url = self.store.settings["public_url"]
            return
        ips = await self.ha.host_ips()
        port = await self.ha.host_port() or int(os.environ.get("HOST_PORT") or 8099)
        if ips:
            self.join_url = f"http://{ips[0]}:{port}/"

    # ---------------------------------------------------------------- state
    def public_settings(self) -> dict[str, Any]:
        s = self.store.settings
        return {
            "holes": [{k: h[k] for k in ("number", "name", "par")} for h in s["holes"]],
            "courses": s["courses"],
            "default_course": s["default_course"],
            "default_laps": s["default_laps"],
            "default_order": s["default_order"],
            "max_strokes": s["max_strokes"],
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "state",
            "game": self.game.public(),
            "settings": self.public_settings(),
            "join_url": self.join_url,
            "image_version": self.image_version,
            "last_message": self.last_message,
            "ha_connected": self.ha.enabled,
            "ha_error": self.ha_error,
            "pin_required": bool(self.options.get("admin_pin")),
        }

    async def broadcast(self) -> None:
        msg = json.dumps(self.snapshot())
        for ws in list(self.clients):
            try:
                await ws.send_str(msg)
            except (ConnectionError, RuntimeError):
                self.clients.discard(ws)

    async def changed(self, events: list[Event] | None = None) -> None:
        """Persist, push to phones and queue Home Assistant side effects."""
        self.store.save_game(self.game.to_dict())
        for ev in events or []:
            if ev.kind == "turn" and ev.data:
                self.effects.put_nowait(lambda d=ev.data: self._on_turn(d))
            elif ev.kind == "finished":
                self.store.record_result(self.game.to_dict(), ev.data["leaderboard"])
                self.effects.put_nowait(lambda d=ev.data: self._on_finish(d))
            elif ev.kind == "unfinished":
                self.store.forget_game(ev.data["game_id"])
            elif ev.kind == "reset":
                self.effects.put_nowait(self._lights_idle)
        await self._render()
        await self.broadcast()
        self._schedule_publish()

    # ---------------------------------------------------------- HA effects
    async def _effects_worker(self) -> None:
        while True:
            job = await self.effects.get()
            try:
                await job()
                self.ha_error = ""
            except Exception as err:  # noqa: BLE001 - never kill the worker
                _LOG.warning("Home Assistant call failed: %s", err)
                self.ha_error = str(err)[:200]

    def _hole_lights(self) -> dict[int, str]:
        return {h["number"]: h["light"] for h in self.store.settings["holes"] if h["light"]}

    async def _light_hole(self, hole: int) -> None:
        if not self.store.settings["lights_enabled"]:
            return
        lights = self._hole_lights()
        on = [lights[hole]] if hole in lights else []
        off = sorted({e for n, e in lights.items() if n != hole} - set(on))
        await self.ha.switch(on, off)

    async def _lights_idle(self) -> None:
        s = self.store.settings
        if s["lights_enabled"] and s["lights_off_when_idle"]:
            await self.ha.switch([], sorted(set(self._hole_lights().values())))

    def turn_message(self, cur: dict[str, Any], include_next_hole: bool) -> str:
        s = self.store.settings
        hole = self.store.hole(cur["hole"])
        nxt = self.game.player(cur.get("next_player_id") or "")
        values = dict(
            player=cur["player"], hole=cur["hole"], hole_name=hole["name"], par=cur["par"],
            step=cur["step"] + 1, steps=cur["steps"],
            next_player=nxt["name"] if nxt else "",
            course=(self.game.s["course"] or {}).get("name", ""),
        )
        parts = []
        if include_next_hole and s.get("next_hole_template"):
            parts.append(fill(s["next_hole_template"], **values))
        parts.append(fill(s["announce_template"], **values))
        return " ".join(p for p in parts if p)

    async def _on_turn(self, cur: dict[str, Any]) -> None:
        # Skip stale turns (several scores entered quickly) so we never
        # announce someone who has already putted.
        now = self.game.current()
        if not now or now["player_id"] != cur["player_id"] or now["step"] != cur["step"]:
            return
        await self._light_hole(cur["hole"])
        new_hole = self.game.s["turn"] == 0 and cur["step"] > 0
        await self.say(self.turn_message(cur, new_hole))

    async def _on_finish(self, data: dict[str, Any]) -> None:
        s = self.store.settings
        board = [r for r in data["leaderboard"] if r["thru"]]
        if board:
            winners = [r for r in board if r["pos"] == 1]
            w = winners[0]
            await self.say(fill(
                s["finish_template"],
                winner=" and ".join(r["name"] for r in winners),
                wins="win" if len(winners) > 1 else "wins",
                strokes=w["strokes"], to_par=fmt_to_par(w["to_par"]),
                to_par_text=to_par_words(w["to_par"]),
            ))
        lights = sorted(set(self._hole_lights().values()))
        if s["lights_enabled"] and s["celebrate"] and lights:
            for _ in range(3):
                await self.ha.switch(lights, [])
                await asyncio.sleep(0.8)
                await self.ha.switch([], lights)
                await asyncio.sleep(0.6)
        if not s["lights_off_when_idle"] and lights:
            await self.ha.switch(lights, [])
        else:
            await self._lights_idle()

    async def say(self, message: str) -> None:
        s = self.store.settings
        self.last_message = message
        if not s["announce_enabled"]:
            return
        await self.ha.speak(s["tts_entity"], s["media_player"], message, s["tts_language"])

    # ---------------------------------------------------- sensors and image
    async def _render(self) -> None:
        names = {h["number"]: h["name"] for h in self.store.settings["holes"]}
        loop = asyncio.get_running_loop()
        self.image = await loop.run_in_executor(
            None, render_leaderboard, self.game.public(), names)
        self.image_version = int(time.time() * 1000)
        if WWW_DIR.is_dir():
            target = WWW_DIR / "backyard_golf"
            try:
                target.mkdir(exist_ok=True)
                (target / "leaderboard.png").write_bytes(self.image)
            except OSError as err:
                _LOG.debug("Could not write leaderboard to www: %s", err)

    def _schedule_publish(self) -> None:
        if self._publish_pending:
            return
        self._publish_pending = True

        async def run() -> None:
            await asyncio.sleep(0.3)
            self._publish_pending = False
            try:
                await self.publish_sensors()
            except (HAError, OSError, asyncio.TimeoutError) as err:
                _LOG.warning("Publishing sensors failed: %s", err)
                self.ha_error = str(err)[:200]

        asyncio.get_running_loop().create_task(run())

    async def _republish_loop(self) -> None:
        # States written through the REST API vanish when Core restarts, so
        # write them again every minute.
        while True:
            await asyncio.sleep(60)
            self._schedule_publish()

    async def publish_sensors(self) -> None:
        if not self.ha.enabled:
            return
        g = self.game
        cur = g.current()
        course = g.s["course"]
        board = g.leaderboard()
        hole = self.store.hole(cur["hole"]) if cur else None
        icon = "mdi:golf"
        leaders = [r for r in board if r.get("leader")]
        sensors: list[tuple[str, Any, dict[str, Any]]] = [
            ("status", g.status, {
                "friendly_name": "Backyard Golf status", "icon": icon,
                "players": len(g.s["players"]), "join_url": self.join_url,
                "game_id": g.s["id"],
            }),
            ("current_player", cur["player"] if cur else "none", {
                "friendly_name": "Backyard Golf current player", "icon": "mdi:account",
                "player_id": cur["player_id"] if cur else None,
                "next_player": (g.player(cur["next_player_id"] or "") or {}).get("name")
                if cur else None,
            }),
            ("current_hole", cur["hole"] if cur else 0, {
                "friendly_name": "Backyard Golf current hole", "icon": "mdi:flag-variant",
                "hole_name": hole["name"] if hole else None,
                "par": cur["par"] if cur else None,
                "step": cur["step"] + 1 if cur else None,
                "steps": cur["steps"] if cur else None,
            }),
            ("course", course["name"] if course else "none", {
                "friendly_name": "Backyard Golf course", "icon": "mdi:map-marker-path",
                "holes": course["holes"] if course else None,
                "laps": course["laps"] if course else None,
                "sequence": course["sequence"] if course else None,
            }),
            ("leader", " & ".join(r["name"] for r in leaders) or "none", {
                "friendly_name": "Backyard Golf leader", "icon": "mdi:trophy",
                "leaderboard": [
                    {k: r[k] for k in ("pos", "name", "thru", "strokes", "to_par", "aces")}
                    for r in board
                ],
            }),
            ("leaderboard", time.strftime("%Y-%m-%dT%H:%M:%S"), {
                "friendly_name": "Backyard Golf leaderboard", "icon": "mdi:image",
                "entity_picture": f"/local/backyard_golf/leaderboard.png?v={self.image_version}",
                "image_url": (self.join_url.rstrip("/") + "/leaderboard.png")
                if self.join_url else None,
            }),
        ]
        await asyncio.gather(*(
            self.ha.set_state(SENSOR_PREFIX + name, state, attrs)
            for name, state, attrs in sensors
        ))

    # ------------------------------------------------------------- helpers
    def is_admin(self, request: web.Request) -> bool:
        if request.remote == INGRESS_IP and request.headers.get("X-Ingress-Path"):
            return True
        pin = str(self.options.get("admin_pin") or "")
        if not pin:
            return True
        return request.headers.get("X-Admin-Pin", "") == pin


def json_error(msg: str, status: int = 400) -> web.Response:
    return web.json_response({"error": msg}, status=status)


async def body(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def build_app(server: Server) -> web.Application:
    routes = web.RouteTableDef()

    @web.middleware
    async def errors(request: web.Request, handler: Any) -> web.StreamResponse:
        try:
            return await handler(request)
        except GameError as err:
            return json_error(str(err))
        except (HAError, asyncio.TimeoutError) as err:
            return json_error(f"Home Assistant: {err}", 502)

    @routes.get("/")
    async def index(request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC / "index.html",
                                headers={"Cache-Control": "no-cache"})

    @routes.get("/ws")
    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=25)
        await ws.prepare(request)
        server.clients.add(ws)
        try:
            await ws.send_str(json.dumps(server.snapshot()))
            async for msg in ws:
                if msg.type == WSMsgType.ERROR:
                    break
        finally:
            server.clients.discard(ws)
        return ws

    @routes.get("/api/state")
    async def state(request: web.Request) -> web.Response:
        snap = server.snapshot()
        snap["is_admin"] = server.is_admin(request)
        return web.json_response(snap)

    @routes.get("/api/whoami")
    async def whoami(request: web.Request) -> web.Response:
        return web.json_response({"is_admin": server.is_admin(request),
                                  "ingress": bool(request.headers.get("X-Ingress-Path"))})

    @routes.post("/api/join")
    async def join(request: web.Request) -> web.Response:
        data = await body(request)
        p = server.game.add_player(data.get("name", ""))
        await server.changed()
        return web.json_response({"player_id": p["id"], "token": p["token"], "name": p["name"]})

    @routes.post("/api/leave")
    async def leave(request: web.Request) -> web.Response:
        data = await body(request)
        p = server.game.player(str(data.get("player_id")))
        if not p or p["token"] != data.get("token"):
            return json_error("Not your player", 403)
        await server.changed(server.game.remove_player(p["id"]))
        return web.json_response({"ok": True})

    @routes.post("/api/score")
    async def score(request: web.Request) -> web.Response:
        data = await body(request)
        events = server.game.record(data.get("strokes", 0), data.get("player_id"),
                                    data.get("step"))
        await server.changed(events)
        return web.json_response({"ok": True})

    @routes.post("/api/announce")
    async def announce(request: web.Request) -> web.Response:
        cur = server.game.current()
        if not cur:
            raise GameError("No game in progress")
        server.effects.put_nowait(lambda: server.say(server.turn_message(cur, False)))
        return web.json_response({"ok": True})

    @routes.get("/api/stats")
    async def stats(request: web.Request) -> web.Response:
        return web.json_response({"players": server.store.all_time(),
                                  "games": server.store.stats["games"][:20]})

    @routes.get("/leaderboard.png")
    async def leaderboard_png(request: web.Request) -> web.Response:
        return web.Response(body=server.image, content_type="image/png",
                            headers={"Cache-Control": "no-cache"})

    @routes.get("/qr.svg")
    async def qr(request: web.Request) -> web.Response:
        data = request.query.get("data") or server.join_url or "http://homeassistant.local:8099/"
        buf = io.BytesIO()
        segno.make(data[:300], error="m").save(buf, kind="svg", scale=8, dark="#0b2915",
                                               light="#ffffff", border=2)
        return web.Response(body=buf.getvalue(), content_type="image/svg+xml")

    # --------------------------------------------------------------- admin
    def admin(handler: Callable[[web.Request, dict[str, Any]], Awaitable[web.Response]]):
        async def wrapped(request: web.Request) -> web.Response:
            if not server.is_admin(request):
                return json_error("Host PIN required", 401)
            return await handler(request, await body(request))
        return wrapped

    async def a_start(request: web.Request, d: dict[str, Any]) -> web.Response:
        s = server.store.settings
        course = server.store.course(d.get("course_id") or s["default_course"])
        if not course:
            raise GameError("Pick a course")
        order = d.get("order_mode") or s["default_order"]
        if order not in ORDER_MODES:
            raise GameError("Unknown turn order")
        if d.get("shuffle"):
            server.game.shuffle()
        events = server.game.start(course, int(d.get("laps") or s["default_laps"]), order,
                                   server.store.pars())
        await server.changed(events)
        return web.json_response({"ok": True})

    async def a_simple(request: web.Request, d: dict[str, Any]) -> web.Response:
        action = request.match_info["action"]
        g = server.game
        if action == "skip":
            events = g.skip()
        elif action == "undo":
            events = g.undo()
        elif action == "end":
            events = g.end()
        elif action == "new":
            events = g.new_game(keep_players=True)
        elif action == "reset":
            events = g.new_game(keep_players=False)
        elif action == "shuffle":
            g.shuffle()
            events = []
        else:
            raise web.HTTPNotFound()
        await server.changed(events)
        return web.json_response({"ok": True})

    async def a_add(request: web.Request, d: dict[str, Any]) -> web.Response:
        p = server.game.add_player(d.get("name", ""))
        await server.changed()
        return web.json_response({"player_id": p["id"]})

    async def a_remove(request: web.Request, d: dict[str, Any]) -> web.Response:
        await server.changed(server.game.remove_player(str(d.get("player_id"))))
        return web.json_response({"ok": True})

    async def a_reorder(request: web.Request, d: dict[str, Any]) -> web.Response:
        server.game.reorder([str(i) for i in d.get("order", [])])
        await server.changed()
        return web.json_response({"ok": True})

    async def a_get_settings(request: web.Request, d: dict[str, Any]) -> web.Response:
        return web.json_response(server.store.settings)

    async def a_save_settings(request: web.Request, d: dict[str, Any]) -> web.Response:
        settings = server.store.update_settings(d)
        await server._discover_join_url()
        await server.changed()
        return web.json_response(settings)

    async def a_entities(request: web.Request, d: dict[str, Any]) -> web.Response:
        if not server.ha.enabled:
            return web.json_response({"lights": [], "media_players": [], "tts": [],
                                      "error": "Not connected to Home Assistant"})
        return web.json_response(await server.ha.entity_choices())

    async def a_test_light(request: web.Request, d: dict[str, Any]) -> web.Response:
        hole = int(d.get("hole") or 0)
        await server._light_hole(hole)
        return web.json_response({"ok": True})

    async def a_test_voice(request: web.Request, d: dict[str, Any]) -> web.Response:
        s = server.store.settings
        msg = str(d.get("message") or "Testing the backyard golf announcer.")[:300]
        await server.ha.speak(s["tts_entity"], s["media_player"], msg, s["tts_language"])
        return web.json_response({"ok": True})

    async def a_clear_stats(request: web.Request, d: dict[str, Any]) -> web.Response:
        server.store.clear_stats()
        return web.json_response({"ok": True})

    async def a_check(request: web.Request, d: dict[str, Any]) -> web.Response:
        return web.json_response({"ok": True})

    routes.post("/api/admin/check")(admin(a_check))
    routes.post("/api/admin/start")(admin(a_start))
    routes.post("/api/admin/add_player")(admin(a_add))
    routes.post("/api/admin/remove_player")(admin(a_remove))
    routes.post("/api/admin/reorder")(admin(a_reorder))
    routes.post("/api/admin/settings")(admin(a_save_settings))
    routes.post("/api/admin/get_settings")(admin(a_get_settings))
    routes.post("/api/admin/entities")(admin(a_entities))
    routes.post("/api/admin/test_light")(admin(a_test_light))
    routes.post("/api/admin/test_voice")(admin(a_test_voice))
    routes.post("/api/admin/clear_stats")(admin(a_clear_stats))
    routes.post("/api/admin/game/{action}")(admin(a_simple))

    app = web.Application(middlewares=[errors])
    app.add_routes(routes)
    app.router.add_static("/static/", STATIC, append_version=True)
    app.on_startup.append(server.startup)
    app.on_cleanup.append(server.cleanup)
    return app


def load_options(path: str) -> dict[str, Any]:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def main() -> None:
    data_dir = os.environ.get("DATA_DIR", "/data")
    options = load_options(os.path.join(data_dir, "options.json"))
    logging.basicConfig(
        level=getattr(logging, str(options.get("log_level", "info")).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    server = Server(data_dir, options)
    port = int(os.environ.get("PORT", 8099))
    _LOG.info("Backyard Golf listening on port %s (Home Assistant %s)", port,
              "connected" if server.ha.enabled else "not configured")
    web.run_app(build_app(server), port=port, print=None)


if __name__ == "__main__":
    main()
