import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backyard_golf"))

from app.game import FINISHED, LOBBY, PLAYING, Game, GameError  # noqa: E402
from app.storage import Store, default_courses  # noqa: E402

PARS = {1: 2, 2: 2, 3: 3, 4: 2}
COURSE = {"id": "t", "name": "Test", "holes": [3, 1]}


def new_game(*names):
    g = Game()
    ids = [g.add_player(n)["id"] for n in names]
    return g, ids


def test_default_courses_start_on_each_hole():
    courses = default_courses()
    starts = {c["holes"][0] for c in courses if c["id"].startswith("cw")}
    assert starts == {1, 2, 3, 4}
    assert next(c for c in courses if c["id"] == "ccw2")["holes"] == [2, 1, 4, 3]


def test_join_rules():
    g, _ = new_game("Ann")
    with pytest.raises(GameError):
        g.add_player("ann")
    with pytest.raises(GameError):
        g.add_player("   ")
    g.start(COURSE, 1, "fixed", PARS)
    with pytest.raises(GameError):
        g.add_player("Bob")


def test_full_game_and_leaderboard():
    g, (a, b) = new_game("Ann", "Bob")
    ev = g.start(COURSE, 2, "fixed", PARS)
    assert ev[0].data["hole"] == 3 and ev[0].data["player"] == "Ann"
    assert g.s["course"]["sequence"] == [3, 1, 3, 1]
    with pytest.raises(GameError):
        g.record(2, player_id=b)  # not Bob's turn
    g.record(1, a)               # ace on hole 3 (par 3)
    ev = g.record(3, b)
    assert ev[0].data["hole"] == 1 and ev[0].data["step"] == 1
    for pid, s in [(a, 2), (b, 2), (a, 2), (b, 1), (a, 3)]:
        g.record(s, pid)
    ev = g.record(2, b)
    assert ev[0].kind == "finished" and g.status == FINISHED
    board = g.leaderboard()
    ann, bob = (next(r for r in board if r["name"] == n) for n in ("Ann", "Bob"))
    assert ann["strokes"] == 8 and ann["to_par"] == -2 and ann["aces"] == 1
    assert bob["strokes"] == 8 and bob["to_par"] == -2
    assert ann["pos"] == bob["pos"] == 1 and ann["tied"]


def test_stale_step_guard_and_undo():
    g, (a, b) = new_game("Ann", "Bob")
    g.start(COURSE, 1, "fixed", PARS)
    g.record(2, a, step=0)
    with pytest.raises(GameError):
        g.record(2, a, step=0)
    g.undo()
    assert g.current()["player_id"] == a
    assert g.s["scores"][a][0] is None


def test_rotate_and_honors_order():
    g, (a, b, c) = new_game("A", "B", "C")
    g.start({"holes": [1, 2, 3]}, 1, "rotate", PARS)
    for pid in (a, b, c):
        g.record(2, pid)
    assert g.s["turn_order"] == [b, c, a]

    g2, (a, b, c) = new_game("A", "B", "C")
    g2.start({"holes": [1, 2]}, 1, "honors", PARS)
    g2.record(3, a)
    g2.record(1, b)
    g2.record(2, c)
    assert g2.s["turn_order"] == [b, c, a]


def test_skip_and_remove_current_player():
    g, (a, b, c) = new_game("A", "B", "C")
    g.start({"holes": [1]}, 1, "fixed", PARS)
    g.skip()
    assert g.current()["player_id"] == b
    g.record(2, b)
    g.record(2, c)
    assert g.current()["player_id"] == a
    ev = g.remove_player(a)
    assert ev[0].kind == "finished"


def test_stats_count_each_game_once(tmp_path):
    store = Store(tmp_path)
    g, (a, b) = new_game("Ann", "Bob")
    g.start({"name": "X", "holes": [1]}, 1, "fixed", PARS)
    g.record(1, a)
    ev = g.record(3, b)
    store.record_result(g.to_dict(), ev[0].data["leaderboard"])
    store.record_result(g.to_dict(), ev[0].data["leaderboard"])  # e.g. after undo/redo
    ann = next(r for r in store.all_time() if r["name"] == "Ann")
    assert ann["games"] == 1 and ann["wins"] == 1 and ann["aces"] == 1
    ev = g.undo()
    assert ev[0].kind == "unfinished" and g.status == PLAYING
    store.forget_game(g.s["id"])
    assert store.all_time() == []


def test_new_game_keeps_players():
    g, _ = new_game("Ann")
    g.start(COURSE, 1, "fixed", PARS)
    g.new_game()
    assert g.status == LOBBY and [p["name"] for p in g.s["players"]] == ["Ann"]
