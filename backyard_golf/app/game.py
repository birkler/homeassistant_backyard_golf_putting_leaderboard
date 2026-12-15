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


def expand_course(course: dict[str, Any], laps: int) -> list[list[int]]:
    """A course's legs ([start hole, target hole]) repeated ``laps`` times."""
    legs = [[int(a), int(b)] for a, b in course.get("legs", [])]
    if not legs:
        raise GameError("Round has no holes")
    return legs * max(1, int(laps))


MAX_SUDDEN_DEATH = 12


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


@dataclass
class Event:
    kind: str  # "turn", "finished", "reset"
    data: dict[str, Any] = field(default_factory=dict)


class Game:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.s: dict[str, Any] = state or self._empty()
        self.s.setdefault("match", False)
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
            "match": False,  # match play: win legs, sudden death on a tie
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
              pars: dict[int, int], match: bool = False, max_putts: int = 6) -> list[Event]:
        if self.status != LOBBY:
            raise GameError("A game is already running")
        if not self.s["players"]:
            raise GameError("Nobody has joined yet")
        if match and len(self.s["players"]) != 2:
            raise GameError("A match needs exactly two players")
        if order_mode not in ORDER_MODES:
            raise GameError("Unknown turn order")
        seq = expand_course(course, laps)
        self.s["course"] = {
            "id": course.get("id"),
            "name": course.get("name") or "Course",
            "legs": [list(leg) for leg in course["legs"]],
            "laps": max(1, int(laps)),
            "sequence": seq,
            "regulation": len(seq),
            "pars": [int(pars.get(b, 2)) for _, b in seq],
            "par_map": {str(k): int(v) for k, v in pars.items()},
        }
        self.s["match"] = match
        self.s["max_putts"] = max(1, int(max_putts))
        self.s["order_mode"] = order_mode
        self.s["scores"] = {p["id"]: [None] * len(seq) for p in self.s["players"]}
        self.s["step"] = 0
        self.s["turn"] = 0
        self.s["turn_order"] = [p["id"] for p in self.s["players"]]
        self.s["status"] = PLAYING
        self.s["leg_winner"] = []
        # Honor: a coin toss decides who putts first on the first hole; after
        # that whoever won the last decided hole keeps it (halves change nothing).
        self.s["honor"] = (secrets.choice([p["id"] for p in self.s["players"]])
                           if match else None)
        self._new_leg()
        self.s["started_at"] = time.time()
        self.s["finished_at"] = None
        self._undo.clear()
        return [self._turn_event()]

    def current(self) -> dict[str, Any] | None:
        """Who is putting and where, or None when no turn is active."""
        if self.status != PLAYING:
            return None
        leg = self.s.get("leg") if self.s["match"] else None
        step = self.s["step"]
        course = self.s["course"]
        start, target = course["sequence"][step]
        if leg:
            # Both players putt the leg; each enters their own count.
            ids = [p["id"] for p in self.s["players"]]
            honor = self.s.get("honor") or ids[0]
            ids.sort(key=lambda i: i != honor)
            pid = None
            name = " and ".join(self.player(i)["name"] for i in ids)
            extra = {
                "honor_id": honor,
                "honor": self.player(honor)["name"],
                "coin_toss": self.honor_from_toss(),
                "order": ids,
                "entered": {i: leg["entered"][i] is not None for i in ids},
                "first_putt": all(v is None for v in leg["entered"].values()),
                "max_putts": self.s.get("max_putts", 6),
            }
        else:
            pid = self.s["turn_order"][self.s["turn"]]
            name = self.player(pid)["name"]
            extra = {}
        return {
            **extra,
            "player_id": pid,
            "player": name,
            "step": step,
            "steps": len(course["sequence"]),
            "regulation": course.get("regulation", len(course["sequence"])),
            "from_hole": start,
            "hole": target,
            "par": course["pars"][step],
            "next_player_id": self._peek_next(),
        }

    def _peek_next(self) -> str | None:
        if self.s["match"]:
            return None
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
        if self.s["match"]:
            raise GameError("Matches are scored one putt at a time")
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

    # --------------------------------------------------- match: putt by putt
    def _new_leg(self) -> None:
        if not self.s["match"]:
            self.s.pop("leg", None)
            return
        self.s["leg"] = {"entered": {p["id"]: None for p in self.s["players"]}}
        self.s.setdefault("leg_winner", [])

    def _check(self, player_id: str, step: int | None) -> dict[str, Any]:
        cur = self.current()
        if not cur or not self.s["match"]:
            raise GameError("No match in progress")
        if not self.player(player_id):
            raise GameError("That player isn't in this match")
        if step is not None and int(step) != cur["step"]:
            raise GameError("That hole is already done")
        return cur

    def enter(self, player_id: str, putts: int, step: int | None = None) -> list[Event]:
        """A player's putt count for the current leg. Both enter, then it's scored."""
        self._check(player_id, step)
        putts = int(putts)
        if not 1 <= putts <= self.s.get("max_putts", 6):
            raise GameError(f"Putts must be between 1 and {self.s.get('max_putts', 6)}")
        self._snapshot()
        leg = self.s["leg"]
        leg["entered"][player_id] = putts
        if any(v is None for v in leg["entered"].values()):
            return [Event("entered", {"player_id": player_id})]
        (a, va), (b, vb) = leg["entered"].items()
        winner = a if va < vb else b if vb < va else None
        return self._close_leg(winner, dict(leg["entered"]))

    def concede(self, player_id: str, step: int | None = None) -> list[Event]:
        """``player_id`` concedes the leg: the opponent wins it."""
        self._check(player_id, step)
        self._snapshot()
        other = next(p["id"] for p in self.s["players"] if p["id"] != player_id)
        scores = dict(self.s["leg"]["entered"])
        return self._close_leg(other, scores, conceded_by=player_id)

    def _close_leg(self, winner: str | None, scores: dict[str, int | None],
                   conceded_by: str | None = None) -> list[Event]:
        step = self.s["step"]
        for pid, n in scores.items():
            self.s["scores"][pid][step] = n
        lw = self.s.setdefault("leg_winner", [])
        while len(lw) <= step:
            lw.append(None)
        lw[step] = {"winner": winner, "conceded_by": conceded_by}
        if winner:
            self.s["honor"] = winner
        self.s["turn"] = len(self.s["turn_order"])
        return [Event("leg", {"step": step, "winner": winner, "conceded_by": conceded_by})] \
            + self._settle()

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
        """Advance to the next leg / finish once everyone has putted."""
        if self.s["turn"] < len(self.s["turn_order"]):
            return [self._turn_event()]
        if self.s["match"] and self._match_decided():
            return [self._finish()]
        if self.s["step"] + 1 >= len(self.s["course"]["sequence"]):
            if not (self.s["match"] and self._extend_sudden_death()):
                return [self._finish()]
        self.s["step"] += 1
        self.s["turn_order"] = self._order_for(self.s["step"])
        self.s["turn"] = 0
        self._new_leg()
        return [self._turn_event()]

    # ------------------------------------------------------------- match play
    def legs_won(self) -> dict[str, int]:
        """Legs won per player in a match."""
        won = {p["id"]: 0 for p in self.s["players"]}
        for lw in self.s.get("leg_winner", []):
            if lw and lw["winner"] in won:
                won[lw["winner"]] += 1
        return won

    def honor_from_toss(self) -> bool:
        """True while the honor still comes from the coin toss (no hole won yet)."""
        return not any(lw and lw.get("winner") for lw in self.s.get("leg_winner", []))

    def legs_done(self) -> int:
        return sum(1 for lw in self.s.get("leg_winner", []) if lw)

    def _match_decided(self) -> bool:
        won = list(self.legs_won().values())
        course = self.s["course"]
        done = self.legs_done()
        reg = course["regulation"]
        if done < reg:
            return abs(won[0] - won[1]) > reg - done
        return won[0] != won[1]

    def _extend_sudden_death(self) -> bool:
        """Tied after regulation: add one more leg (continuing the course)."""
        course = self.s["course"]
        extra = len(course["sequence"]) - course["regulation"]
        if extra >= MAX_SUDDEN_DEATH:
            return False
        leg = course["legs"][len(course["sequence"]) % len(course["legs"])]
        course["sequence"].append(list(leg))
        course["pars"].append(int(course.get("par_map", {}).get(str(leg[1]), 2)))
        for sc in self.s["scores"].values():
            sc.append(None)
        return True

    def match_result(self) -> dict[str, Any] | None:
        """Ryder Cup style status: "2 UP", "AS", "DORMIE", final "3&2" / "1 UP".

        ``running`` holds the status after each completed leg, for the
        hole-by-hole strip: {"leader": player id or None, "lead": n}.
        """
        if not self.s["match"] or not self.s["course"]:
            return None
        ids = [p["id"] for p in self.s["players"]]
        a, b = ids
        running: list[dict[str, Any] | None] = []
        lead = 0  # >0: a leads
        thru = 0
        legs = self.s.get("leg_winner", [])
        for i in range(len(self.s["course"]["sequence"])):
            lw = legs[i] if i < len(legs) else None
            if not lw:
                running.append(None)
                continue
            thru += 1
            lead += (lw["winner"] == a) - (lw["winner"] == b)
            running.append({"leader": a if lead > 0 else b if lead < 0 else None,
                            "lead": abs(lead), "won": lw["winner"],
                            "conceded_by": lw.get("conceded_by")})
        reg = self.s["course"]["regulation"]
        left = max(0, reg - thru)
        leader = a if lead > 0 else b if lead < 0 else None
        n = abs(lead)
        out = {"leader": leader, "lead": n, "thru": thru, "to_play": left,
               "running": running, "dormie": False, "winner": None}
        if self.status != FINISHED:
            out["dormie"] = bool(leader and left and n == left)
            out["text"] = f"{n} UP" if leader else "AS"
            out["spoken"] = f"{n} up" if leader else "all square"
            return out
        if not leader:
            # Still tied after the sudden-death cap: fewer total putts wins.
            tot = {i: sum(x for x in self.s["scores"][i] if x) for i in ids}
            leader = a if tot[a] <= tot[b] else b
            out.update(winner=leader, leader=leader, text="AS*", spoken="on total putts",
                       detail="won on total putts")
            return out
        out["winner"] = leader
        if thru > reg:
            out.update(text=f"{n} UP", spoken=f"{n} up at the {ordinal(thru)}",
                       detail=f"won at the {ordinal(thru)} (sudden death)")
        elif thru < reg:
            out.update(text=f"{n}&{left}", spoken=f"{n} and {left}")
        else:
            out.update(text=f"{n} UP", spoken=f"{n} up")
        return out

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
        won = self.legs_won() if self.s["match"] else {}
        for r in rows:
            r["legs_won"] = won.get(r["id"], 0)
        if self.s["match"]:
            res = self.match_result() or {}
            rows.sort(key=lambda r: (r["id"] != res.get("leader"),))
        else:
            rows.sort(key=lambda r: (r["thru"] == 0, r["to_par"], r["strokes"], -r["aces"]))
        pos = 0
        prev_key = None
        for i, r in enumerate(rows):
            key = ((r["id"] != (self.match_result() or {}).get("leader"))
                   if self.s["match"] else (r["thru"] == 0, r["to_par"], r["strokes"]))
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
        d["result"] = self.match_result()
        return d


PALETTE = [
    "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#42d4f4",
    "#f032e6", "#9a6324", "#469990", "#808000", "#000075", "#e6beff",
]
