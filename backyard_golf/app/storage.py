"""Settings, saved game and all-time stats, kept as JSON files in /data."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)

HOLE_COUNT = 4


def default_courses() -> list[dict[str, Any]]:
    """Eight courses: start at each hole, go clockwise or counter-clockwise."""
    courses = []
    base = list(range(1, HOLE_COUNT + 1))
    for start in base:
        cw = base[start - 1:] + base[:start - 1]
        ccw = [cw[0]] + list(reversed(cw[1:]))
        courses.append({"id": f"cw{start}", "name": f"Clockwise from {start}", "holes": cw})
        courses.append({"id": f"ccw{start}", "name": f"Counter-clockwise from {start}",
                        "holes": ccw})
    courses.append({"id": "cross", "name": "Criss-cross", "holes": [1, 3, 2, 4]})
    return courses


DEFAULT_SETTINGS: dict[str, Any] = {
    "holes": [
        {"number": n, "name": f"Hole {n}", "par": 2, "light": ""}
        for n in range(1, HOLE_COUNT + 1)
    ],
    "courses": default_courses(),
    "default_course": "cw1",
    "default_laps": 2,
    "default_order": "fixed",
    "max_strokes": 6,
    "lights_enabled": True,
    "lights_off_when_idle": True,
    "celebrate": True,
    "announce_enabled": True,
    "media_player": "",
    "tts_entity": "",
    "tts_language": "",
    "announce_template": "{player}, you're up on {hole_name}.",
    "next_hole_template": "On to {hole_name}, par {par}.",
    "finish_template": "Game over! {winner} {wins} with {strokes} putts, {to_par_text}.",
    "public_url": "",
}


class Store:
    def __init__(self, data_dir: str | os.PathLike) -> None:
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings = self._merge_defaults(self._read("settings.json", {}))
        self.stats: dict[str, Any] = self._read("stats.json", {"games": []})

    # ------------------------------------------------------------------ files
    def _read(self, name: str, default: Any) -> Any:
        path = self.dir / name
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            return default
        except (OSError, ValueError) as err:
            _LOG.warning("Could not read %s (%s); starting fresh", path, err)
            return default

    def _write(self, name: str, data: Any) -> None:
        path = self.dir / name
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(path)

    # --------------------------------------------------------------- settings
    @staticmethod
    def _merge_defaults(saved: dict[str, Any]) -> dict[str, Any]:
        out = json.loads(json.dumps(DEFAULT_SETTINGS))
        out.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
        # Always exactly four holes, numbered 1..4.
        holes = {int(h.get("number", 0)): h for h in out["holes"] if isinstance(h, dict)}
        out["holes"] = [
            {**DEFAULT_SETTINGS["holes"][n - 1], **holes.get(n, {}), "number": n}
            for n in range(1, HOLE_COUNT + 1)
        ]
        return out

    def update_settings(self, new: dict[str, Any]) -> dict[str, Any]:
        merged = self._merge_defaults({**self.settings, **new})
        merged["courses"] = validate_courses(merged["courses"])
        merged["max_strokes"] = max(1, min(12, int(merged["max_strokes"])))
        merged["default_laps"] = max(1, min(9, int(merged["default_laps"])))
        for h in merged["holes"]:
            h["par"] = max(1, min(9, int(h.get("par") or 2)))
            h["name"] = str(h.get("name") or f"Hole {h['number']}")[:30]
            h["light"] = str(h.get("light") or "")
        self.settings = merged
        self._write("settings.json", merged)
        return merged

    def hole(self, number: int) -> dict[str, Any]:
        return self.settings["holes"][int(number) - 1]

    def pars(self) -> dict[int, int]:
        return {h["number"]: int(h["par"]) for h in self.settings["holes"]}

    def course(self, course_id: str) -> dict[str, Any] | None:
        return next((c for c in self.settings["courses"] if c["id"] == course_id), None)

    # ------------------------------------------------------------------- game
    def load_game(self) -> dict[str, Any] | None:
        return self._read("game.json", None)

    def save_game(self, state: dict[str, Any]) -> None:
        self._write("game.json", state)

    # ------------------------------------------------------------------ stats
    # Only finished games are stored; all-time numbers are computed from them,
    # so re-recording a game (after an undo) never double counts.
    def record_result(self, game: dict[str, Any], board: list[dict[str, Any]]) -> None:
        played = [r for r in board if r["thru"]]
        self.forget_game(game["id"], save=False)
        if played:
            course = game["course"]
            self.stats["games"].insert(0, {
                "id": game["id"],
                "finished_at": game.get("finished_at") or time.time(),
                "course": course["name"],
                "holes": len(course["sequence"]),
                "results": [
                    {"name": r["name"], "pos": r["pos"], "strokes": r["strokes"],
                     "to_par": r["to_par"], "thru": r["thru"], "aces": r["aces"]}
                    for r in played
                ],
            })
            del self.stats["games"][1000:]
        self._write("stats.json", self.stats)

    def forget_game(self, game_id: str, save: bool = True) -> None:
        self.stats["games"] = [g for g in self.stats["games"] if g["id"] != game_id]
        if save:
            self._write("stats.json", self.stats)

    def all_time(self) -> list[dict[str, Any]]:
        players: dict[str, dict[str, Any]] = {}
        for g in reversed(self.stats["games"]):
            multi = len(g["results"]) > 1
            for r in g["results"]:
                st = players.setdefault(r["name"].strip().lower(), {
                    "name": r["name"], "games": 0, "wins": 0, "holes": 0, "strokes": 0,
                    "to_par": 0, "aces": 0, "best_to_par": None, "best_course": None,
                })
                st["name"] = r["name"]
                st["games"] += 1
                st["wins"] += 1 if multi and r["pos"] == 1 else 0
                st["holes"] += r["thru"]
                st["strokes"] += r["strokes"]
                st["to_par"] += r["to_par"]
                st["aces"] += r.get("aces", 0)
                if r["thru"] == g["holes"] and (
                        st["best_to_par"] is None or r["to_par"] < st["best_to_par"]):
                    st["best_to_par"] = r["to_par"]
                    st["best_course"] = g["course"]
        rows = []
        for st in players.values():
            holes = st["holes"] or 1
            rows.append({
                **st,
                "avg": round(st["strokes"] / holes, 2),
                "avg_to_par": round(st["to_par"] / holes, 2),
                "win_rate": round(st["wins"] / st["games"], 2) if st["games"] else 0,
            })
        rows.sort(key=lambda r: (-r["wins"], r["avg_to_par"], -r["games"]))
        return rows

    def clear_stats(self) -> None:
        self.stats = {"games": []}
        self._write("stats.json", self.stats)


def validate_courses(courses: Any) -> list[dict[str, Any]]:
    out = []
    seen = set()
    for i, c in enumerate(courses or []):
        try:
            holes = [int(h) for h in c.get("holes", [])]
        except (TypeError, ValueError):
            continue
        holes = [h for h in holes if 1 <= h <= HOLE_COUNT]
        if not holes:
            continue
        cid = str(c.get("id") or f"c{i}")[:40]
        while cid in seen:
            cid += "x"
        seen.add(cid)
        out.append({"id": cid, "name": str(c.get("name") or f"Course {i + 1}")[:40],
                    "holes": holes[:36]})
    return out or default_courses()
