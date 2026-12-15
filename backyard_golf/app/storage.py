"""Settings, saved game and all-time stats, kept as JSON files in /data."""

from __future__ import annotations

import itertools
import json
import random
import logging
import os
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)

HOLE_COUNT = 4


FLAG_COLORS = ("red", "white", "yellow", "blue")
RANDOM_COURSE = "random"
PROGRESSIVE = "progressive"  # tournament: short holes early, long holes in the final


def chain_legs(order: list[int]) -> list[list[int]]:
    """Flag order 1,2,3,4 -> holes 1>2, 2>3, 3>4, 4>1 (start at a flag, putt to the next).

    Internally a hole is called a "leg" ([start flag, target flag]) so it isn't
    confused with the four physical flags/cups, which the settings call holes.
    """
    return [[order[i], order[(i + 1) % len(order)]] for i in range(len(order))]


def default_courses() -> list[dict[str, Any]]:
    """Every ordering of the four flags: 4! = 24 rounds of four holes each."""
    names = {n: FLAG_COLORS[n - 1].capitalize() for n in range(1, HOLE_COUNT + 1)}
    courses = []
    for order in itertools.permutations(range(1, HOLE_COUNT + 1)):
        courses.append({
            "id": "o" + "".join(map(str, order)),
            "name": " → ".join(names[n] for n in order),
            "legs": chain_legs(list(order)),
        })
    return courses


# Distances between flags in meters (same both ways), measured on the green.
DEFAULT_DISTANCES = {
    "red-white": 2.6, "blue-white": 4.2, "white-yellow": 6.1,
    "blue-yellow": 2.3, "red-yellow": 3.7, "blue-red": 2.4,
}


def pair_key(c1: str, c2: str) -> str:
    return "-".join(sorted((c1, c2)))


DEFAULT_SETTINGS: dict[str, Any] = {
    "holes": [
        {"number": n, "name": FLAG_COLORS[n - 1].capitalize(), "color": FLAG_COLORS[n - 1],
         "par": 2, "light": ""}
        for n in range(1, HOLE_COUNT + 1)
    ],
    "courses": default_courses(),
    "default_course": PROGRESSIVE,
    "match_laps": 1,
    "final_laps": 1,
    "max_strokes": 6,
    "lights_enabled": True,
    "lights_off_when_idle": True,
    "celebrate": True,
    "announce_enabled": True,
    "media_player": "",
    "tts_entity": "",
    "tts_language": "",
    "announce_template": "{player}, from {from} to {to}, {distance}.",
    "next_hole_template": "",
    "honor_template": "{honor} has the honor.",
    "toss_template": "{honor} wins the coin toss and has the honor.",
    "leg_template": "{hole_result}. {status}.",
    "match_template": "Next match, {round}: {a} versus {b}.",
    "match_result_template": "{winner} wins the {round} against {loser}, {result}.",
    "champion_template": "{champion} is the champion! Congratulations!",
    "distances": dict(DEFAULT_DISTANCES),
    "units": "both",  # metric, imperial or both
    "guest_link": "external",  # external (HA public URL + public_path) or local
    "public_path": "golftournament",
    "public_url": "",
}


class Store:
    def __init__(self, data_dir: str | os.PathLike) -> None:
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings = self._merge_defaults(self._read("settings.json", {}))
        self.stats: dict[str, Any] = self._read("stats.json", {"games": []})
        self.stats.setdefault("games", [])
        self.stats.setdefault("tournaments", [])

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
        for k in ("match_laps", "final_laps"):
            merged[k] = max(1, min(9, int(merged[k])))
        dist = {}
        for k, v in (merged.get("distances") or {}).items():
            parts = str(k).split("-")
            if len(parts) == 2 and all(p in FLAG_COLORS for p in parts) and parts[0] != parts[1]:
                try:
                    dist[pair_key(*parts)] = round(max(0.0, float(v)), 2)
                except (TypeError, ValueError):
                    pass
        merged["distances"] = {**DEFAULT_DISTANCES, **dist}
        if merged["guest_link"] not in ("external", "local"):
            merged["guest_link"] = "external"
        merged["public_path"] = str(merged["public_path"] or "golftournament").strip("/")[:40]
        if merged["units"] not in ("metric", "imperial", "both"):
            merged["units"] = "both"
        for h in merged["holes"]:
            h["par"] = max(1, min(9, int(h.get("par") or 2)))
            h["name"] = str(h.get("name") or FLAG_COLORS[h["number"] - 1].capitalize())[:30]
            if h.get("color") not in FLAG_COLORS:
                h["color"] = FLAG_COLORS[h["number"] - 1]
            h["light"] = str(h.get("light") or "")
        self.settings = merged
        self._write("settings.json", merged)
        return merged

    def hole(self, number: int) -> dict[str, Any]:
        return self.settings["holes"][int(number) - 1]

    def distance(self, a: int, b: int) -> float | None:
        """Meters from hole a's flag to hole b's flag."""
        ca, cb = self.hole(a)["color"], self.hole(b)["color"]
        if ca == cb:
            return None
        return self.settings["distances"].get(pair_key(ca, cb))

    def distance_text(self, meters: float | None, spoken: bool = False) -> str:
        if meters is None:
            return ""
        total_in = round(meters / 0.0254)
        ft, inch = divmod(total_in, 12)
        units = self.settings["units"]
        if spoken:
            if units == "imperial":
                return f"{ft} feet {inch}" if inch else f"{ft} feet"
            return f"{meters:g} meters"
        metric, imperial = f"{meters:g} m", f"{ft}′{inch}″"
        return {"metric": metric, "imperial": imperial}.get(units, f"{metric} · {imperial}")

    def pars(self) -> dict[int, int]:
        return {h["number"]: int(h["par"]) for h in self.settings["holes"]}

    def course(self, course_id: str) -> dict[str, Any] | None:
        if course_id == PROGRESSIVE:
            return None
        if course_id == RANDOM_COURSE:
            order = list(range(1, HOLE_COUNT + 1))
            random.shuffle(order)
            return {"id": RANDOM_COURSE, "name": self.course_name(chain_legs(order), order),
                    "legs": chain_legs(order)}
        return next((c for c in self.settings["courses"] if c["id"] == course_id), None)

    def course_length(self, legs: list[list[int]]) -> float:
        return round(sum(self.distance(a, b) or 0 for a, b in legs), 2)

    def courses_with_length(self) -> list[dict[str, Any]]:
        return [{**c, "length_m": self.course_length(c["legs"])} for c in self.settings["courses"]]

    def difficulty_tiers(self) -> list[list[dict[str, Any]]]:
        """Courses grouped by total distance, shortest group first."""
        tiers: dict[float, list[dict[str, Any]]] = {}
        for c in self.courses_with_length():
            tiers.setdefault(round(c["length_m"], 1), []).append(c)
        return [tiers[k] for k in sorted(tiers)]

    def course_for_round(self, round_index: int, total_rounds: int) -> dict[str, Any]:
        """Pick a course whose difficulty grows with the bracket round."""
        tiers = self.difficulty_tiers()
        if total_rounds <= 1 or len(tiers) == 1:
            level = len(tiers) - 1
        else:
            level = round(round_index * (len(tiers) - 1) / (total_rounds - 1))
        return dict(random.choice(tiers[level]))

    def course_name(self, legs: list[list[int]], order: list[int] | None = None) -> str:
        name = {h["number"]: h["name"] for h in self.settings["holes"]}
        if order:
            return " → ".join(name[n] for n in order)
        return ", ".join(f"{name[a]}→{name[b]}" for a, b in legs)

    # ------------------------------------------------------------------- game
    def load_game(self) -> dict[str, Any] | None:
        return self._read("game.json", None)

    def load_tournament(self) -> dict[str, Any] | None:
        return self._read("tournament.json", None)

    def save_tournament(self, state: dict[str, Any] | None) -> None:
        if state is None:
            (self.dir / "tournament.json").unlink(missing_ok=True)
        else:
            self._write("tournament.json", state)

    def save_game(self, state: dict[str, Any]) -> None:
        self._write("game.json", state)

    # ------------------------------------------------------------------ stats
    # Only finished games are stored; all-time numbers are computed from them,
    # so re-recording a game (after an undo) never double counts.
    def record_tournament(self, summary: dict[str, Any]) -> None:
        self.forget_game(summary["id"], save=False)
        self.stats["tournaments"].insert(0, summary)
        del self.stats["tournaments"][500:]
        self._write("stats.json", self.stats)

    def forget_game(self, game_id: str, save: bool = True) -> None:
        self.stats["games"] = [g for g in self.stats["games"] if g["id"] != game_id]
        self.stats["tournaments"] = [t for t in self.stats["tournaments"] if t["id"] != game_id]
        if save:
            self._write("stats.json", self.stats)

    def all_time(self) -> list[dict[str, Any]]:
        """All-time match-play record per player name."""
        players: dict[str, dict[str, Any]] = {}
        for t in reversed(self.stats["tournaments"]):
            for r in t["players"]:
                st = players.setdefault(r["name"].strip().lower(), {
                    "name": r["name"], "tournaments": 0, "titles": 0, "finals": 0,
                    "matches": 0, "wins": 0, "losses": 0, "legs_won": 0, "legs_halved": 0,
                    "legs_lost": 0, "aces": 0, "putts": 0, "legs": 0,
                })
                st["name"] = r["name"]
                st["tournaments"] += 1
                st["titles"] += r["name"] == t["champion"]
                st["finals"] += r["name"] in (t["champion"], t["runner_up"])
                for k in ("matches", "wins", "losses", "legs_won", "legs_halved", "legs_lost",
                          "aces"):
                    st[k] += r.get(k, 0)
                st["putts"] += r.get("putts", 0)
                st["legs"] += r.get("legs", 0)
        rows = []
        for st in players.values():
            rows.append({**st,
                         "avg_putts": round(st["putts"] / st["legs"], 2) if st["legs"] else None,
                         "win_rate": round(st["wins"] / st["matches"], 2) if st["matches"] else 0})
        rows.sort(key=lambda r: (-r["titles"], -r["finals"], -r["wins"], r["losses"],
                                 -(r["legs_won"] - r["legs_lost"])))
        return rows

    def clear_stats(self) -> None:
        self.stats = {"games": [], "tournaments": []}
        self._write("stats.json", self.stats)


def validate_courses(courses: Any) -> list[dict[str, Any]]:
    """Keep well-formed courses. Old saved courses (a plain hole order) become legs."""
    out = []
    seen = set()
    for i, c in enumerate(courses or []):
        try:
            if "legs" in c:
                legs = [[int(a), int(b)] for a, b in c["legs"]]
            else:
                legs = chain_legs([int(h) for h in c.get("holes", [])])
        except (TypeError, ValueError):
            continue
        legs = [leg for leg in legs if all(1 <= h <= HOLE_COUNT for h in leg)]
        if not legs:
            continue
        cid = str(c.get("id") or f"c{i}")[:40]
        while cid in seen or cid in (RANDOM_COURSE, PROGRESSIVE):
            cid += "x"
        seen.add(cid)
        out.append({"id": cid, "name": str(c.get("name") or f"Course {i + 1}")[:60],
                    "legs": legs[:36]})
    return out or default_courses()
