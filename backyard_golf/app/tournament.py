"""Knockout tournament: a raffle draws the bracket, winners move on to a final.

Every match is a two-player ``Game`` in match play over one round of four
start→end legs (sudden death on a tie). Matches are played one after another
because there is only one green.
"""

from __future__ import annotations

import copy
import math
import secrets
import time
from typing import Any, Callable

from .game import FINISHED, ORDER_ROTATE, Event, Game, GameError

UNDO_DEPTH = 200


def round_name(round_index: int, total_rounds: int) -> str:
    left = total_rounds - round_index
    if left == 1:
        return "Final"
    if left == 2:
        return "Semi-final"
    if left == 3:
        return "Quarter-final"
    return f"Round of {2 ** left}"


def raffle(items: list[Any]) -> list[Any]:
    out = list(items)
    for i in range(len(out) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        out[i], out[j] = out[j], out[i]
    return out


class Tournament:
    """``course_for(round_index, total_rounds)`` returns (course, laps) for a match."""

    def __init__(self, state: dict[str, Any],
                 course_for: Callable[[int, int], tuple[dict[str, Any], int]],
                 pars: dict[int, int], max_putts: int = 6) -> None:
        self.s = state
        self.max_putts = max_putts
        self.course_for = course_for
        self.pars = pars
        self._undo: list[dict[str, Any]] = []
        m = self.current_match()
        self.game: Game | None = Game(m["game"]) if m and m.get("game") else None

    # ------------------------------------------------------------- creation
    @classmethod
    def create(cls, players: list[dict[str, Any]], course_for, pars,
               max_putts: int = 6) -> tuple[
            "Tournament", list[Event]]:
        if len(players) < 2:
            raise GameError("A tournament needs at least two players")
        draw = raffle([{k: p[k] for k in ("id", "name", "color")} for p in players])
        size = 2 ** math.ceil(math.log2(len(draw)))
        byes = size - len(draw)
        rounds_total = int(math.log2(size))
        # First round: the first `byes` drawn players get a free pass, the rest
        # are paired in draw order. Shuffle the match order so byes are spread.
        first = []
        it = iter(draw)
        for _ in range(byes):
            first.append([next(it)["id"], None])
        rest = list(it)
        for i in range(0, len(rest), 2):
            first.append([rest[i]["id"], rest[i + 1]["id"]])
        first = raffle(first) if byes else first
        rounds = []
        for r in range(rounds_total):
            count = size // 2 ** (r + 1)
            rounds.append([{
                "id": f"r{r}m{m}", "round": r, "a": None, "b": None,
                "winner": None, "bye": False, "result": "", "game": None,
            } for m in range(count)])
        for m, (a, b) in enumerate(first):
            rounds[0][m]["a"], rounds[0][m]["b"] = a, b
        t = cls({
            "id": secrets.token_hex(4),
            "status": "playing",
            "players": draw,
            "rounds": rounds,
            "started_at": time.time(),
            "finished_at": None,
            "champion": None,
            "runner_up": None,
        }, course_for, pars, max_putts)
        for match in rounds[0]:
            if match["b"] is None:
                match["bye"] = True
                t._set_winner(match, match["a"], "bye")
        return t, [Event("draw", {"players": [p["name"] for p in draw]})] + t._start_next()

    # --------------------------------------------------------------- lookups
    def to_dict(self) -> dict[str, Any]:
        if self.game:
            m = self.current_match()
            if m:
                m["game"] = self.game.to_dict()
        return copy.deepcopy(self.s)

    def name(self, pid: str | None) -> str:
        return next((p["name"] for p in self.s["players"] if p["id"] == pid), "?")

    def player(self, pid: str) -> dict[str, Any] | None:
        return next((p for p in self.s["players"] if p["id"] == pid), None)

    def current_match(self) -> dict[str, Any] | None:
        for rnd in self.s["rounds"]:
            for m in rnd:
                if m["winner"] is None and m["a"] and m["b"]:
                    return m
        return None

    def round_label(self, match: dict[str, Any]) -> str:
        return round_name(match["round"], len(self.s["rounds"]))

    def eliminated(self) -> set[str]:
        out = set()
        for rnd in self.s["rounds"]:
            for m in rnd:
                if m["winner"]:
                    loser = m["b"] if m["winner"] == m["a"] else m["a"]
                    if loser:
                        out.add(loser)
        return out

    # ------------------------------------------------------------------ play
    def _snapshot(self) -> None:
        self._undo.append(self.to_dict())
        del self._undo[:-UNDO_DEPTH]

    def _play(self, fn) -> list[Event]:
        if not self.game or self.s["status"] != "playing":
            raise GameError("No match in progress")
        self._snapshot()
        try:
            events = fn(self.game)
        except GameError:
            self._undo.pop()
            raise
        return self._after(events)

    def enter(self, player_id: str, putts: int, step: int | None = None) -> list[Event]:
        return self._play(lambda g: g.enter(player_id, putts, step))

    def concede(self, player_id: str, step: int | None = None) -> list[Event]:
        return self._play(lambda g: g.concede(player_id, step))

    def undo(self) -> list[Event]:
        if not self._undo:
            raise GameError("Nothing to undo")
        self.s = self._undo.pop()
        m = self.current_match()
        self.game = Game(m["game"]) if m and m.get("game") else None
        events = [Event("unfinished", {"game_id": self.s["id"]})]
        if self.game and self.game.status != FINISHED:
            events.append(Event("turn", self.game.current() or {}))
        return events

    def end(self) -> list[Event]:
        """Stop early: no champion is crowned."""
        self._snapshot()
        self.s["status"] = "finished"
        self.s["finished_at"] = time.time()
        self.game = None
        return [Event("tournament_ended", {})]

    def _after(self, events: list[Event]) -> list[Event]:
        out = []
        for ev in events:
            if ev.kind != "finished":
                out.append(ev)
                continue
            m = self.current_match()
            res = self.game.match_result()
            m["game"] = self.game.to_dict()
            winner = res["winner"]
            loser = m["b"] if winner == m["a"] else m["a"]
            out.append(Event("match_finished", {
                "match": m["id"], "round": self.round_label(m),
                "winner": self.name(winner), "loser": self.name(loser),
                "result": res["spoken"], "game": m["game"],
                "leaderboard": ev.data["leaderboard"],
            }))
            self._set_winner(m, winner, res["text"])
            self.game = None
            out.extend(self._start_next())
        return out

    def _set_winner(self, match: dict[str, Any], winner: str, result: str) -> None:
        match["winner"] = winner
        match["result"] = result
        r, idx = match["round"], int(match["id"].split("m")[1])
        if r + 1 < len(self.s["rounds"]):
            nxt = self.s["rounds"][r + 1][idx // 2]
            nxt["a" if idx % 2 == 0 else "b"] = winner
        else:
            self.s["champion"] = winner
            self.s["runner_up"] = match["b"] if winner == match["a"] else match["a"]

    def _start_next(self) -> list[Event]:
        if self.s["champion"]:
            self.s["status"] = "finished"
            self.s["finished_at"] = time.time()
            return [Event("champion", {"champion": self.name(self.s["champion"]),
                                       "runner_up": self.name(self.s["runner_up"])})]
        m = self.current_match()
        if not m:
            return []
        label = self.round_label(m)
        course, laps = self.course_for(m["round"], len(self.s["rounds"]))
        pair = raffle([m["a"], m["b"]])  # coin toss for who putts first
        g = Game()
        g.s["players"] = [dict(self.player(pid), token="") for pid in pair]
        events = g.start(course, laps, ORDER_ROTATE, self.pars, match=True,
                         max_putts=self.max_putts)
        self.game = g
        m["game"] = g.to_dict()
        return [Event("match_start", {
            "round": label, "a": self.name(pair[0]), "b": self.name(pair[1]),
            "course": course["name"],
        })] + events

    # ---------------------------------------------------------------- public
    def public(self) -> dict[str, Any]:
        d = self.to_dict()
        cur = self.current_match()
        total = len(d["rounds"])
        for rnd in d["rounds"]:
            for m in rnd:
                m.pop("game", None)
                m["a_name"] = self.name(m["a"]) if m["a"] else None
                m["b_name"] = self.name(m["b"]) if m["b"] else None
                m["current"] = bool(cur and cur["id"] == m["id"])
        d["round_names"] = [round_name(i, total) for i in range(total)]
        d["current_match"] = cur["id"] if cur else None
        d["current_round"] = self.round_label(cur) if cur else None
        d["eliminated"] = sorted(self.eliminated())
        d["champion_name"] = self.name(d["champion"]) if d["champion"] else None
        d["runner_up_name"] = self.name(d["runner_up"]) if d["runner_up"] else None
        d["can_undo"] = bool(self._undo)
        d["standings"] = self.standings()
        return d

    def standings(self) -> list[dict[str, Any]]:
        """Match-play table: how far each player got, matches and legs won/halved/lost."""
        total = len(self.s["rounds"])
        per: dict[str, dict[str, Any]] = {
            p["id"]: {"id": p["id"], "name": p["name"], "color": p["color"], "matches": 0,
                      "wins": 0, "losses": 0, "legs_won": 0, "legs_halved": 0, "legs_lost": 0,
                      "aces": 0, "putts": 0, "legs": 0, "reached": 0, "out": False}
            for p in self.s["players"]
        }
        live = self.current_match()
        for rnd in self.s["rounds"]:
            for m in rnd:
                for pid in (m["a"], m["b"]):
                    if pid:
                        per[pid]["reached"] = max(per[pid]["reached"], m["round"])
                game = None
                if live and m["id"] == live["id"] and self.game:
                    game = self.game.s
                elif m.get("game") and m["winner"] and not m["bye"]:
                    game = m["game"]
                if m["winner"] and not m["bye"]:
                    loser = m["b"] if m["winner"] == m["a"] else m["a"]
                    per[m["winner"]]["wins"] += 1
                    per[loser]["losses"] += 1
                    per[loser]["out"] = True
                    per[m["winner"]]["matches"] += 1
                    per[loser]["matches"] += 1
                if not game:
                    continue
                ids = [p["id"] for p in game["players"]]
                for i, lw in enumerate(game.get("leg_winner", [])):
                    if not lw:
                        continue
                    for me in ids:
                        st = per[me]
                        n = game["scores"][me][i]
                        if n is not None:
                            st["legs"] += 1
                            st["putts"] += n
                            st["aces"] += n == 1
                        key = ("legs_halved" if lw["winner"] is None else
                               "legs_won" if lw["winner"] == me else "legs_lost")
                        st[key] += 1
        champ = self.s["champion"]
        rows = list(per.values())
        for r in rows:
            r["status"] = ("Champion" if r["id"] == champ else
                           ("Out in " if r["out"] else "In ") + round_name(r["reached"], total))
            r["avg_putts"] = round(r["putts"] / r["legs"], 2) if r["legs"] else None
        rows.sort(key=lambda r: (r["id"] != champ, r["out"], -r["reached"], -r["wins"],
                                 -(r["legs_won"] - r["legs_lost"]), r["name"].lower()))
        return rows

    def summary(self) -> dict[str, Any]:
        """Per-player totals for the all-time stats."""
        return {
            "id": self.s["id"],
            "finished_at": self.s["finished_at"] or time.time(),
            "champion": self.name(self.s["champion"]),
            "runner_up": self.name(self.s["runner_up"]),
            "players": [
                {k: r[k] for k in ("name", "matches", "wins", "losses", "legs_won",
                                   "legs_halved", "legs_lost", "aces", "putts", "legs")}
                for r in self.standings()
            ],
        }
