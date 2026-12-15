"""Web server for the backyard putting competition add-on."""

from __future__ import annotations

import asyncio
import io
import ipaddress
import json
import secrets
import logging
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import segno
from aiohttp import WSMsgType, web

from .game import Event, Game, GameError
from .access import Access
from .ha import HAError, HomeAssistant
from .render import render_bracket, render_lobby
from .storage import Store
from .tournament import Tournament

_LOG = logging.getLogger("backyard_golf")

STATIC = Path(__file__).parent / "static"
INGRESS_IP = "172.30.32.2"
SENSOR_PREFIX = "sensor.backyard_golf_"
WWW_DIR = Path(os.environ.get("WWW_DIR", "/homeassistant/www"))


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
        self.access = Access(data_dir)
        self.options = options
        self.ha = HomeAssistant()
        saved = self.store.load_game()
        self.game = Game(saved) if saved else Game()  # lobby + quick games
        tour = self.store.load_tournament()
        self.tour: Tournament | None = (
            Tournament(tour, self.course_for, self.store.pars(),
                       self.store.settings["max_strokes"]) if tour else None)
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
        """The link guests open: custom, Home Assistant's public URL, or the LAN address."""
        s = self.store.settings
        if s.get("public_url"):
            self.join_url = s["public_url"].rstrip("/") + "/"
            return
        if s.get("guest_link") == "external":
            ext = await self.ha.external_url()
            if ext:
                path = "/" + str(s.get("public_path") or "golftournament").strip("/")
                self.join_url = ext.rstrip("/") + path + "/"
                return
        ips = await self.ha.host_ips()
        port = await self.ha.host_port() or int(os.environ.get("HOST_PORT") or 8099)
        if ips:
            self.join_url = f"http://{ips[0]}:{port}/"

    def qr_link(self) -> str:
        base = self.join_url or "http://homeassistant.local:8099/"
        return f"{base}?code={self.access.current_code()}"

    # ---------------------------------------------------------------- state
    def course_for(self, round_index: int, total_rounds: int) -> tuple[dict[str, Any], int]:
        s = self.store.settings
        course = self.store.course(s["default_course"])
        if course is None:  # "progressive" or a deleted course
            course = self.store.course_for_round(round_index, total_rounds)
        laps = s["final_laps"] if round_index == total_rounds - 1 else s["match_laps"]
        return course, laps

    def tour_running(self) -> bool:
        return bool(self.tour and self.tour.s["status"] == "playing")

    def active(self) -> Game:
        """The game whose turns are being played right now."""
        if self.tour_running() and self.tour.game:
            return self.tour.game
        return self.game

    def hole_label(self, n: int) -> str:
        return self.store.hole(n)["name"]

    def public_settings(self) -> dict[str, Any]:
        s = self.store.settings
        return {
            "holes": [{k: h[k] for k in ("number", "name", "par", "color")} for h in s["holes"]],
            "distances": s["distances"],
            "units": s["units"],
            "match_laps": s["match_laps"],
            "final_laps": s["final_laps"],
            "courses": self.store.courses_with_length(),
            "default_course": s["default_course"],
            "max_strokes": s["max_strokes"],
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "state",
            "game": self.active().public(),
            "lobby": self.game.public()["players"],
            "tournament": self.tour.public() if self.tour else None,
            "settings": self.public_settings(),
            "join_url": self.join_url,
            "image_version": self.image_version,
            "last_message": self.last_message,
            "ha_connected": self.ha.enabled,
            "ha_error": self.ha_error,
            "pin_required": bool(self.options.get("admin_pin")),
            "code_expires": self.access.code_expires(),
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
        self.store.save_tournament(self.tour.to_dict() if self.tour else None)
        for ev in events or []:
            if ev.kind == "turn" and ev.data:
                self.effects.put_nowait(lambda d=ev.data: self._on_turn(d))
            elif ev.kind == "leg" and not any(e.kind == "match_finished" for e in events):
                self.effects.put_nowait(lambda d=ev.data: self.say(self.leg_message(d)))
            elif ev.kind == "draw":
                self.effects.put_nowait(lambda d=ev.data: self.say(
                    "The draw is done. " + str(len(d["players"])) + " players are in the "
                    "tournament. Good luck!"))
            elif ev.kind == "match_start":
                self.effects.put_nowait(lambda d=ev.data: self.say(fill(
                    self.store.settings["match_template"], **d)))
            elif ev.kind == "match_finished":
                self.effects.put_nowait(lambda d=ev.data: self.say(fill(
                    self.store.settings["match_result_template"], **d)))
            elif ev.kind == "champion":
                self.store.record_tournament(self.tour.summary())
                self.effects.put_nowait(lambda d=ev.data: self._on_champion(d))
            elif ev.kind == "tournament_ended":
                self.effects.put_nowait(self._lights_idle)
            elif ev.kind == "unfinished":
                self.store.forget_game(ev.data["game_id"])
                if self.tour and self.tour.s["status"] == "playing":
                    self.store.forget_game(self.tour.s["id"])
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
        game = self.active()
        hole = self.store.hole(cur["hole"])
        start = self.store.hole(cur["from_hole"])
        values = dict(
            player=cur["player"], par=cur["par"],
            hole=cur["step"] + 1, holes=cur["steps"],
            to=hole["name"], to_color=hole["color"],
            distance=self.store.distance_text(
                self.store.distance(cur["from_hole"], cur["hole"]), spoken=True),
            **{"from": start["name"], "from_color": start["color"]},
            course=(game.s["course"] or {}).get("name", ""),
            honor=cur.get("honor", ""),
        )
        parts = []
        if include_next_hole and s.get("next_hole_template"):
            parts.append(fill(s["next_hole_template"], **values))
        if cur.get("honor"):
            first = cur["step"] == 0 and cur.get("coin_toss")
            tpl = s.get("toss_template") if first else s.get("honor_template")
            if tpl:
                parts.append(fill(tpl, **values))
        parts.append(fill(s["announce_template"], **values))
        return " ".join(p for p in parts if p)

    def leg_message(self, leg: dict[str, Any]) -> str:
        """Spoken after each hole: who won it and how the match stands."""
        g = self.active()
        name = lambda pid: (g.player(pid) or {}).get("name", "")  # noqa: E731
        if leg["conceded_by"]:
            result = f"{name(leg['conceded_by'])} concedes, {name(leg['winner'])} wins the hole"
        elif leg["winner"]:
            result = f"{name(leg['winner'])} wins the hole"
        else:
            result = "Hole halved"
        res = g.match_result() or {}
        if res.get("leader"):
            status = f"{name(res['leader'])} {res['lead']} up"
            if res.get("dormie"):
                status += ", dormie"
        else:
            status = "All square"
        return fill(self.store.settings["leg_template"], hole_result=result, leg_result=result,
                    status=status)

    async def _on_turn(self, cur: dict[str, Any]) -> None:
        # Skip stale turns (several putts entered quickly) so we never
        # announce someone who has already putted.
        now = self.active().current()
        if not now or now["step"] != cur["step"] or now["player"] != cur["player"]:
            return
        await self._light_hole(cur["hole"])
        await self.say(self.turn_message(cur, cur["step"] > 0))

    async def _on_champion(self, data: dict[str, Any]) -> None:
        await self.say(fill(self.store.settings["champion_template"], **data))
        await self._celebrate()

    async def _celebrate(self) -> None:
        s = self.store.settings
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
        if self.tour:
            self.image = await loop.run_in_executor(
                None, render_bracket, self.tour.public(), self.active().public(), names,
                self._leg_distance_text())
        else:
            self.image = await loop.run_in_executor(
                None, render_lobby, self.game.public()["players"])
        self.image_version = int(time.time() * 1000)
        if WWW_DIR.is_dir():
            target = WWW_DIR / "backyard_golf"
            try:
                target.mkdir(exist_ok=True)
                (target / "leaderboard.png").write_bytes(self.image)
            except OSError as err:
                _LOG.debug("Could not write leaderboard to www: %s", err)

    def _leg_distance_text(self) -> str:
        cur = self.active().current()
        if not cur:
            return ""
        return self.store.distance_text(self.store.distance(cur["from_hole"], cur["hole"]))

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
        g = self.active()
        cur = g.current()
        course = g.s["course"]
        hole = self.store.hole(cur["hole"]) if cur else None
        start = self.store.hole(cur["from_hole"]) if cur else None
        t = self.tour.public() if self.tour else None
        cm = next((m for r in t["rounds"] for m in r if m["current"]), None) if t else None
        res = g.match_result() if cm else None
        icon = "mdi:golf"
        match_leader = (g.player(res["leader"]) or {}).get("name") if res and res.get("leader") \
            else None
        sensors: list[tuple[str, Any, dict[str, Any]]] = [
            ("status", (t["status"] if t else g.status), {
                "friendly_name": "Backyard Golf status", "icon": icon,
                "players": len(t["players"] if t else g.s["players"]),
                "join_url": self.join_url,
                "game_id": g.s["id"],
            }),
            ("current_player", cur["player"] if cur else "none", {
                "friendly_name": "Backyard Golf current player", "icon": "mdi:account",
                "player_id": cur["player_id"] if cur else None,
                "honor": cur.get("honor") if cur else None,
                "entered": [(g.player(k) or {}).get("name")
                            for k, v in (cur.get("entered") or {}).items() if v] if cur else None,
            }),
            ("current_flag", cur["hole"] if cur else 0, {
                "friendly_name": "Backyard Golf target flag", "icon": "mdi:flag-variant",
                "flag_name": hole["name"] if hole else None,
                "flag_color": hole["color"] if hole else None,
                "from_flag": cur["from_hole"] if cur else None,
                "from_name": start["name"] if start else None,
                "from_color": start["color"] if start else None,
                "distance_m": self.store.distance(cur["from_hole"], cur["hole"]) if cur else None,
                "par": cur["par"] if cur else None,
            }),
            ("current_hole", f"{start['name']} → {hole['name']}" if cur else "none", {
                "friendly_name": "Backyard Golf current hole", "icon": "mdi:golf-tee",
                "number": cur["step"] + 1 if cur else None,
                "of": cur["steps"] if cur else None,
                "distance_m": self.store.distance(cur["from_hole"], cur["hole"]) if cur else None,
                "from_color": start["color"] if start else None,
                "to_color": hole["color"] if hole else None,
            }),
            ("match", f"{cm['a_name']} vs {cm['b_name']}" if cm else "none", {
                "friendly_name": "Backyard Golf match", "icon": "mdi:sword-cross",
                "round": t["current_round"] if t else None,
                "score": res["text"] if res else None,
                "thru": res["thru"] if res else None,
                "to_play": res["to_play"] if res else None,
                "dormie": res["dormie"] if res else None,
                "leader": match_leader,
            }),
            ("tournament", (t["status"] if t else "none"), {
                "friendly_name": "Backyard Golf tournament", "icon": "mdi:tournament",
                "round": t["current_round"] if t else None,
                "champion": t["champion_name"] if t else None,
                "runner_up": t["runner_up_name"] if t else None,
                "remaining": [p["name"] for p in t["players"]
                              if p["id"] not in t["eliminated"]] if t else None,
            }),
            ("course", course["name"] if course else "none", {
                "friendly_name": "Backyard Golf course", "icon": "mdi:map-marker-path",
                "holes": [[self.store.hole(a)["name"], self.store.hole(b)["name"]]
                          for a, b in course["legs"]] if course else None,
                "laps": course["laps"] if course else None,
                "sequence": course["sequence"] if course else None,
            }),
            ("leader", (t["champion_name"] if t and t["champion_name"] else
                        match_leader or "none"), {
                "friendly_name": "Backyard Golf leader", "icon": "mdi:trophy",
                "standings": [
                    {"name": r["name"], "status": r["status"], "wins": r["wins"],
                     "losses": r["losses"], "holes_won": r["legs_won"],
                     "holes_halved": r["legs_halved"], "holes_lost": r["legs_lost"],
                     "aces": r["aces"]}
                    for r in t["standings"]
                ] if t else None,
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
        """Host controls: the sidebar panel always; elsewhere with the PIN.

        Without a PIN only phones on the local network (no proxy in between)
        can host, so the page is never hostable from the internet by default.
        """
        if request.remote == INGRESS_IP and request.headers.get("X-Ingress-Path"):
            return True
        pin = str(self.options.get("admin_pin") or "")
        if pin:
            given = request.headers.get("X-Admin-Pin") or request.query.get("pin") or ""
            return secrets.compare_digest(given, pin)
        return is_local(request)

    def session_player(self, request: web.Request) -> str | None:
        token = request.headers.get("X-Session") or request.query.get("s")
        return self.access.player_for(token)

    def require_player(self, request: web.Request) -> None:
        if self.is_admin(request) or self.session_player(request):
            return
        raise web.HTTPUnauthorized(
            text=json.dumps({"error": "Your session has expired. Scan the QR code to join "
                                      "again.", "session": "expired"}),
            content_type="application/json")


def is_local(request: web.Request) -> bool:
    """A direct request from a private network address (not through a proxy)."""
    if request.headers.get("X-Forwarded-For") or request.headers.get("X-Real-IP"):
        return False
    try:
        return ipaddress.ip_address(request.remote or "").is_private
    except ValueError:
        return False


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
        if not server.is_admin(request) and not server.access.code_ok(data.get("code")):
            return json_error("Scan the QR code by the green to join. Codes change every "
                              "24 hours.", 403)
        name = " ".join(str(data.get("name") or "").split())
        # Same name again (new phone, or the 24-hour session ran out): pick it back up.
        existing = next((p for p in server.game.s["players"]
                         if p["name"].lower() == name.lower()), None)
        if existing:
            p = existing
        else:
            if server.tour_running():
                raise GameError("The tournament has started. Join the next one!")
            p = server.game.add_player(name)
            await server.changed()
        token = server.access.new_session(p["id"])
        return web.json_response({"player_id": p["id"], "token": token, "name": p["name"],
                                  "rejoined": bool(existing)})

    @routes.post("/api/leave")
    async def leave(request: web.Request) -> web.Response:
        pid = server.session_player(request)
        if not pid:
            return json_error("Not your player", 403)
        if server.tour_running():
            raise GameError("You can't leave during the tournament")
        server.access.drop_player(pid)
        await server.changed(server.game.remove_player(pid))
        return web.json_response({"ok": True})

    @routes.post("/api/putts")
    async def putts(request: web.Request) -> web.Response:
        """A player's putt count for the current hole."""
        server.require_player(request)
        data = await body(request)
        if not server.tour_running():
            raise GameError("No match in progress")
        events = server.tour.enter(str(data.get("player_id")), data.get("putts", 0),
                                   data.get("step"))
        await server.changed(events)
        return web.json_response({"ok": True})

    @routes.post("/api/concede")
    async def concede(request: web.Request) -> web.Response:
        """``player_id`` concedes the current hole to the opponent."""
        server.require_player(request)
        data = await body(request)
        if not server.tour_running():
            raise GameError("No match in progress")
        events = server.tour.concede(str(data.get("player_id")), data.get("step"))
        await server.changed(events)
        return web.json_response({"ok": True})

    @routes.post("/api/announce")
    async def announce(request: web.Request) -> web.Response:
        server.require_player(request)
        cur = server.active().current()
        if not cur:
            raise GameError("No game in progress")
        server.effects.put_nowait(lambda: server.say(server.turn_message(cur, False)))
        return web.json_response({"ok": True})

    @routes.get("/api/stats")
    async def stats(request: web.Request) -> web.Response:
        return web.json_response({"players": server.store.all_time(),
                                  "tournaments": server.store.stats["tournaments"][:20]})

    @routes.get("/leaderboard.png")
    async def leaderboard_png(request: web.Request) -> web.Response:
        return web.Response(body=server.image, content_type="image/png",
                            headers={"Cache-Control": "no-cache"})

    @routes.get("/qr.svg")
    async def qr(request: web.Request) -> web.Response:
        # The QR code holds the join code, so only joined phones and the host get it.
        server.require_player(request)
        data = server.qr_link()
        buf = io.BytesIO()
        segno.make(data[:300], error="m").save(buf, kind="svg", scale=8, dark="#0b2915",
                                               light="#ffffff", border=2)
        return web.Response(body=buf.getvalue(), content_type="image/svg+xml",
                            headers={"Cache-Control": "no-store"})

    # --------------------------------------------------------------- admin
    def admin(handler: Callable[[web.Request, dict[str, Any]], Awaitable[web.Response]]):
        async def wrapped(request: web.Request) -> web.Response:
            if not server.is_admin(request):
                return json_error("Host PIN required", 401)
            return await handler(request, await body(request))
        return wrapped

    async def a_start(request: web.Request, d: dict[str, Any]) -> web.Response:
        s = server.store.settings
        if server.tour_running():
            raise GameError("A tournament is running")
        if d.get("course_id"):
            s["default_course"] = d["course_id"]
        for k in ("match_laps", "final_laps"):
            if d.get(k):
                s[k] = max(1, min(9, int(d[k])))
        server.store.update_settings({})
        server.tour, events = Tournament.create(
            server.game.s["players"], server.course_for, server.store.pars(),
            server.store.settings["max_strokes"])
        await server.changed(events)
        return web.json_response({"ok": True})

    async def a_simple(request: web.Request, d: dict[str, Any]) -> web.Response:
        action = request.match_info["action"]
        g = server.game
        t = server.tour
        if t and action in ("undo", "end") and (t.s["status"] == "playing"
                                                        or action == "undo"):
            events = getattr(t, action)()
            await server.changed(events)
            return web.json_response({"ok": True})
        if t and action in ("undo", "end"):
            raise GameError("The tournament is over")
        if action not in ("new", "reset", "shuffle"):
            raise GameError("No tournament in progress")
        server.tour = None
        if action == "reset":
            server.access.clear()
        if action == "shuffle":
            g.shuffle()
            events = []
        else:
            events = g.new_game(keep_players=action == "new")
        await server.changed(events)
        return web.json_response({"ok": True})

    async def a_add(request: web.Request, d: dict[str, Any]) -> web.Response:
        if server.tour_running():
            raise GameError("The tournament has started")
        p = server.game.add_player(d.get("name", ""))
        await server.changed()
        return web.json_response({"player_id": p["id"]})

    async def a_remove(request: web.Request, d: dict[str, Any]) -> web.Response:
        if server.tour_running():
            raise GameError("Players can't be removed during a tournament. End it first.")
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

    async def a_join_code(request: web.Request, d: dict[str, Any]) -> web.Response:
        if d.get("new"):
            server.access.new_code()
            await server.broadcast()
        return web.json_response({"code": server.access.current_code(),
                                  "expires": server.access.code_expires(),
                                  "link": server.qr_link()})

    routes.post("/api/admin/check")(admin(a_check))
    routes.post("/api/admin/join_code")(admin(a_join_code))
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
    web.run_app(build_app(server), port=port, print=None,
                access_log=_LOG if options.get("log_level") == "debug" else None)


if __name__ == "__main__":
    main()
