"""Pure game logic for the backyard putting competition.

No I/O happens here: the server owns a ``Game`` and calls its methods, then
reacts to the returned events (announce, switch lights, publish sensors).
"""

from __future__ import annotations

import copy
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

LOBBY = "lobby"
PLAYING = "playing"
FINISHED = "finished"

ORDER_FIXED = "fixed"  # same order on every hole
ORDER_ROTATE = "rotate"  # first player moves to the back each hole
ORDER_HONORS = "honors"  # best score on the previous hole goes first
ORDER_MODES = (ORDER_FIXED, ORDER_ROTATE, ORDER_HONORS)

MAX_PLAYERS = 24
MAX_NAME = 20
UNDO_DEPTH = 100


class GameError(Exception):
    """A user-facing error (bad request, wrong turn, ...)."""


def expand_course(course: dict[str, Any], laps: int) -> list[int]:
    """Repeat a course's hole order ``laps`` times."""
    holes = [int(h) for h in course.get("holes", [])]
    if not holes:
        raise GameError("Course has no holes")
    return holes * max(1, int(laps))


@dataclass
class Event:
    kind: str  # "turn", "finished", "reset"
    data: dict[str, Any] = field(default_factory=dict)


class Game:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.s: dict[str, Any] = state or self._empty()
        self._undo: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "id": secrets.token_hex(4),
            "status": LOBBY,
            "players": [],  # [{id, name, token, color}]
            "course": None,  # snapshot {id, name, holes, laps, sequence, pars}
            "order_mode": ORDER_FIXED,
            "scores": {},  # pid -> [strokes|None per step]
            "step": 0,
            "turn_order": [],
            "turn": 0,
            "started_at": None,
            "finished_at": None,
        }

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.s)

    @property
    def status(self) -> str:
        return self.s["status"]

    def player(self, pid: str) -> dict[str, Any] | None:
        return next((p for p in self.s["players"] if p["id"] == pid), None)

    def add_player(self, name: str) -> dict[str, Any]:
        name = " ".join(str(name or "").split())[:MAX_NAME]
        if not name:
            raise GameError("Please enter a name")
        if self.status != LOBBY:
            raise GameError("The game has already started. Wait for the next one!")
        if len(self.s["players"]) >= MAX_PLAYERS:
            raise GameError("The game is full")
        if any(p["name"].lower() == name.lower() for p in self.s["players"]):
            raise GameError(f"{name} has already joined. Pick another name.")
        p = {
            "id": secrets.token_hex(4),
            "name": name,
            "token": secrets.token_urlsafe(12),
            "color": PALETTE[len(self.s["players"]) % len(PALETTE)],
        }
        self.s["players"].append(p)
        return p

    def remove_player(self, pid: str) -> list[Event]:
        p = self.player(pid)
        if not p:
            raise GameError("No such player")
        self._snapshot()
        self.s["players"].remove(p)
        self.s["scores"].pop(pid, None)
        if self.status == PLAYING:
            order = self.s["turn_order"]
            idx = order.index(pid) if pid in order else -1
            if idx >= 0:
                order.remove(pid)
                if idx < self.s["turn"]:
                    self.s["turn"] -= 1
            if not self.s["players"]:
                return self.new_game(keep_players=False)
            return self._settle()
        return []

    def reorder(self, ids: list[str]) -> None:
        if self.status != LOBBY:
            raise GameError("Order can only change in the lobby")
        by_id = {p["id"]: p for p in self.s["players"]}
        if sorted(ids) != sorted(by_id):
            raise GameError("Order must list every player once")
        self.s["players"] = [by_id[i] for i in ids]

    def shuffle(self) -> None:
        if self.status != LOBBY:
            raise GameError("Order can only change in the lobby")
        players = self.s["players"]
        for i in range(len(players) - 1, 0, -1):
            j = secrets.randbelow(i + 1)
            players[i], players[j] = players[j], players[i]

    # ------------------------------------------------------------------- play
    def start(self, course: dict[str, Any], laps: int, order_mode: str,
              pars: dict[int, int]) -> list[Event]:
        if self.status != LOBBY:
            raise GameError("A game is already running")
        if not self.s["players"]:
            raise GameError("Nobody has joined yet")
        if order_mode not in ORDER_MODES:
            raise GameError("Unknown turn order")
        seq = expand_course(course, laps)
        self.s["course"] = {
            "id": course.get("id"),
            "name": course.get("name") or "Course",
            "holes": [int(h) for h in course["holes"]],
            "laps": max(1, int(laps)),
            "sequence": seq,
            "pars": [int(pars.get(h, 2)) for h in seq],
        }
        self.s["order_mode"] = order_mode
        self.s["scores"] = {p["id"]: [None] * len(seq) for p in self.s["players"]}
        self.s["step"] = 0
        self.s["turn"] = 0
        self.s["turn_order"] = [p["id"] for p in self.s["players"]]
        self.s["status"] = PLAYING
        self.s["started_at"] = time.time()
        self.s["finished_at"] = None
        self._undo.clear()
        return [self._turn_event()]

    def current(self) -> dict[str, Any] | None:
        """Who is putting and where, or None when no turn is active."""
        if self.status != PLAYING:
            return None
        pid = self.s["turn_order"][self.s["turn"]]
        step = self.s["step"]
        course = self.s["course"]
        return {
            "player_id": pid,
            "player": self.player(pid)["name"],
            "step": step,
            "steps": len(course["sequence"]),
            "hole": course["sequence"][step],
            "par": course["pars"][step],
            "next_player_id": self._peek_next(),
        }

    def _peek_next(self) -> str | None:
        order, turn = self.s["turn_order"], self.s["turn"]
        if turn + 1 < len(order):
            return order[turn + 1]
        if self.s["step"] + 1 < len(self.s["course"]["sequence"]):
            return self._order_for(self.s["step"] + 1)[0]
        return None

    def record(self, strokes: int, player_id: str | None = None,
               step: int | None = None) -> list[Event]:
        """Record strokes for the current player and advance the turn.

        ``player_id`` / ``step`` are optional guards so that a stale phone (or a
        double tap) can't write a score into somebody else's turn.
        """
        cur = self.current()
        if not cur:
            raise GameError("No game in progress")
        if player_id and player_id != cur["player_id"]:
            raise GameError(f"It's {cur['player']}'s turn now")
        if step is not None and int(step) != cur["step"]:
            raise GameError("That hole is already done")
        strokes = int(strokes)
        if strokes < 1 or strokes > 20:
            raise GameError("Strokes must be between 1 and 20")
        self._snapshot()
        self.s["scores"][cur["player_id"]][cur["step"]] = strokes
        self.s["turn"] += 1
        return self._settle()

    def skip(self) -> list[Event]:
        """Send the current player to the back of this hole's queue."""
        cur = self.current()
        if not cur:
            raise GameError("No game in progress")
        order, turn = self.s["turn_order"], self.s["turn"]
        if turn >= len(order) - 1:
            raise GameError("Nobody else is waiting on this hole")
        self._snapshot()
        order.append(order.pop(turn))
        return [self._turn_event()]

    def undo(self) -> list[Event]:
        if not self._undo:
            raise GameError("Nothing to undo")
        was_finished = self.status == FINISHED
        self.s = self._undo.pop()
        events = [self._turn_event()] if self.status == PLAYING else []
        if was_finished and self.status != FINISHED:
            events.insert(0, Event("unfinished", {"game_id": self.s["id"]}))
        return events

    def end(self) -> list[Event]:
        if self.status != PLAYING:
            raise GameError("No game in progress")
        self._snapshot()
        return [self._finish()]

    def new_game(self, keep_players: bool = True) -> list[Event]:
        players = self.s["players"] if keep_players else []
        self.s = self._empty()
        self.s["players"] = players
        self._undo.clear()
        return [Event("reset")]

    # -------------------------------------------------------------- internals
    def _snapshot(self) -> None:
        self._undo.append(copy.deepcopy(self.s))
        del self._undo[:-UNDO_DEPTH]

    def _settle(self) -> list[Event]:
        """Advance to the next hole / finish once everyone has putted."""
        if self.s["turn"] < len(self.s["turn_order"]):
            return [self._turn_event()]
        if self.s["step"] + 1 >= len(self.s["course"]["sequence"]):
            return [self._finish()]
        self.s["step"] += 1
        self.s["turn_order"] = self._order_for(self.s["step"])
        self.s["turn"] = 0
        return [self._turn_event()]

    def _order_for(self, step: int) -> list[str]:
        prev = list(self.s["turn_order"])
        mode = self.s["order_mode"]
        if mode == ORDER_ROTATE:
            base = [p["id"] for p in self.s["players"]]
            k = step % len(base)
            return base[k:] + base[:k]
        if mode == ORDER_HONORS:
            last = step - 1
            return sorted(prev, key=lambda pid: self.s["scores"][pid][last] or 99)
        return [p["id"] for p in self.s["players"]]

    def _turn_event(self) -> Event:
        return Event("turn", self.current() or {})

    def _finish(self) -> Event:
        self.s["status"] = FINISHED
        self.s["finished_at"] = time.time()
        board = self.leaderboard()
        return Event("finished", {"leaderboard": board})

    # ------------------------------------------------------------ leaderboard
    def leaderboard(self) -> list[dict[str, Any]]:
        course = self.s["course"]
        rows = []
        for p in self.s["players"]:
            scores = self.s["scores"].get(p["id"], [])
            played = [(i, s) for i, s in enumerate(scores) if s is not None]
            strokes = sum(s for _, s in played)
            par = sum(course["pars"][i] for i, _ in played) if course else 0
            rows.append({
                "id": p["id"],
                "name": p["name"],
                "color": p["color"],
                "thru": len(played),
                "strokes": strokes,
                "to_par": strokes - par,
                "aces": sum(1 for _, s in played if s == 1),
                "birdies": sum(1 for i, s in played
                               if course and s == course["pars"][i] - 1 and s > 1),
                "avg": round(strokes / len(played), 2) if played else None,
                "best": min((s for _, s in played), default=None),
                "scores": scores,
            })
        rows.sort(key=lambda r: (r["thru"] == 0, r["to_par"], r["strokes"], -r["aces"]))
        pos = 0
        prev_key = None
        for i, r in enumerate(rows):
            key = (r["thru"] == 0, r["to_par"], r["strokes"])
            if key != prev_key:
                pos = i + 1
                prev_key = key
            r["pos"] = pos
        tied_first = [r for r in rows if r["pos"] == 1]
        for r in rows:
            r["tied"] = sum(1 for o in rows if o["pos"] == r["pos"]) > 1
        if tied_first and rows and rows[0]["thru"]:
            for r in tied_first:
                r["leader"] = True
        return rows

    def public(self) -> dict[str, Any]:
        """State safe to send to every client (no player tokens)."""
        d = self.to_dict()
        for p in d["players"]:
            p.pop("token", None)
        d["current"] = self.current()
        d["leaderboard"] = self.leaderboard()
        d["can_undo"] = bool(self._undo)
        return d


PALETTE = [
    "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#42d4f4",
    "#f032e6", "#9a6324", "#469990", "#808000", "#000075", "#e6beff",
]
