import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backyard_golf"))

from app.game import FINISHED, LOBBY, PLAYING, Game, GameError  # noqa: E402
from app.tournament import Tournament  # noqa: E402
from app.storage import Store, default_courses  # noqa: E402

PARS = {1: 2, 2: 2, 3: 3, 4: 2}
COURSE = {"id": "t", "name": "Test", "legs": [[1, 3], [3, 1]]}


def new_game(*names):
    g = Game()
    ids = [g.add_player(n)["id"] for n in names]
    return g, ids


def test_default_courses_are_all_flag_orders():
    courses = default_courses()
    assert len(courses) == 24  # 4!
    c = next(c for c in courses if c["id"] == "o2143")
    assert c["legs"] == [[2, 1], [1, 4], [4, 3], [3, 2]]
    assert c["name"] == "White → Red → Blue → Yellow"
    assert all(a != b for c in courses for a, b in c["legs"])


def test_old_saved_courses_are_converted(tmp_path):
    store = Store(tmp_path)
    s = store.update_settings({"courses": [{"id": "x", "name": "X", "holes": [1, 2, 3, 4]}]})
    assert s["courses"][0]["legs"] == [[1, 2], [2, 3], [3, 4], [4, 1]]
    assert store.course("random")["legs"][0][0] in (1, 2, 3, 4)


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
    assert g.s["course"]["sequence"] == [[1, 3], [3, 1], [1, 3], [3, 1]]
    assert ev[0].data["from_hole"] == 1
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
    g.start({"legs": [[1, 2], [2, 3], [3, 1]]}, 1, "rotate", PARS)
    for pid in (a, b, c):
        g.record(2, pid)
    assert g.s["turn_order"] == [b, c, a]

    g2, (a, b, c) = new_game("A", "B", "C")
    g2.start({"legs": [[1, 2], [2, 1]]}, 1, "honors", PARS)
    g2.record(3, a)
    g2.record(1, b)
    g2.record(2, c)
    assert g2.s["turn_order"] == [b, c, a]


def test_skip_and_remove_current_player():
    g, (a, b, c) = new_game("A", "B", "C")
    g.start({"legs": [[4, 1]]}, 1, "fixed", PARS)
    g.skip()
    assert g.current()["player_id"] == b
    g.record(2, b)
    g.record(2, c)
    assert g.current()["player_id"] == a
    ev = g.remove_player(a)
    assert ev[0].kind == "finished"


def test_tournament_stats_are_match_play(tmp_path):
    store = Store(tmp_path)
    g, _ = new_game("A", "B", "C", "D")
    t, _ = Tournament.create(g.s["players"], lambda r, n: (ROUND, 1), PARS)
    while t.s["status"] == "playing":
        finish_match(t)
    rows = t.standings()
    assert rows[0]["status"] == "Champion" and rows[0]["wins"] == 2
    assert rows[1]["status"] == "Out in Final"
    assert sum(r["legs_won"] for r in rows) == sum(r["legs_lost"] for r in rows)
    store.record_tournament(t.summary())
    store.record_tournament(t.summary())  # recorded again after an undo: no double count
    champ = store.all_time()[0]
    assert champ["titles"] == 1 and champ["finals"] == 1 and champ["wins"] == 2
    store.forget_game(t.s["id"])
    assert store.all_time() == []


def test_new_game_keeps_players():
    g, _ = new_game("Ann")
    g.start(COURSE, 1, "fixed", PARS)
    g.new_game()
    assert g.status == LOBBY and [p["name"] for p in g.s["players"]] == ["Ann"]


ROUND = {"id": "r", "name": "R", "legs": [[1, 2], [2, 3], [3, 4], [4, 1]]}


def match(*names):
    g, ids = new_game(*names)
    g.start(ROUND, 1, "rotate", PARS, match=True)
    return g, ids


def putt(g, a_score, b_score):
    """Both players enter their putts for the current leg."""
    ids = [p["id"] for p in g.s["players"]]
    step = g.s["step"]
    g.enter(ids[1], b_score, step)
    return g.enter(ids[0], a_score, step)


def test_match_ends_early_when_decided():
    g, (a, b) = match("Ann", "Bob")
    putt(g, 1, 3)
    assert g.match_result()["text"] == "1 UP"
    putt(g, 3, 2)
    r = g.match_result()
    assert r["text"] == "AS" and not r["dormie"]
    putt(g, 2, 3)
    r = g.match_result()
    assert r["text"] == "1 UP" and r["dormie"] and r["to_play"] == 1
    assert [x["lead"] for x in r["running"][:3]] == [1, 0, 1]
    assert [x["won"] for x in r["running"][:3]] == [a, b, a]

    g2, (a, b) = match("Ann", "Bob")
    putt(g2, 1, 3)
    putt(g2, 2, 3)
    ev = putt(g2, 2, 4)  # 3 up with 1 to play
    assert ev[-1].kind == "finished"
    r = g2.match_result()
    assert (r["winner"], r["text"], r["spoken"]) == (a, "3&1", "3 and 1")


def test_match_sudden_death():
    g, (a, b) = match("Ann", "Bob")
    for _ in range(4):
        putt(g, 2, 2)
    assert g.status == PLAYING and len(g.s["course"]["sequence"]) == 5
    assert g.current()["from_hole"] == 1  # continues the course: Red -> White
    ev = putt(g, 3, 2)
    assert ev[-1].kind == "finished"
    assert g.match_result()["winner"] == b
    assert g.match_result()["text"] == "1 UP"
    assert "sudden death" in g.match_result()["detail"]


def finish_match(t):
    """The first player in the current match wins every leg 1 to 3."""
    mid = t.current_match()["id"]
    evs = []
    while t.game and t.current_match()["id"] == mid:
        a, b = (p["id"] for p in t.game.s["players"])
        step = t.game.s["step"]
        t.enter(a, 1, step)
        evs = t.enter(b, 3, step)
    return evs


def test_knockout_with_byes_reaches_a_final():
    g, ids = new_game("A", "B", "C", "D", "E")
    t, ev = Tournament.create(g.s["players"], lambda r, n: (ROUND, 1), PARS)
    assert ev[0].kind == "draw" and ev[1].kind == "match_start"
    rounds = t.s["rounds"]
    assert [len(r) for r in rounds] == [4, 2, 1]
    assert sum(m["bye"] for m in rounds[0]) == 3
    seen = []
    while t.s["status"] == "playing":
        m = t.current_match()
        seen.append(t.round_label(m))
        evs = finish_match(t)
    assert seen.count("Final") == 1
    assert evs[-1].kind == "champion"
    assert t.s["champion"] and t.s["runner_up"]
    assert len(t.eliminated()) == 4
    summary = t.summary()
    assert sum(p["matches"] for p in summary["players"]) == 2 * 4  # 4 real matches


def test_tournament_undo_reopens_finished_match(tmp_path):
    g, _ = new_game("A", "B")
    t, _ = Tournament.create(g.s["players"], lambda r, n: (ROUND, 1), PARS)
    finish_match(t)
    assert t.s["status"] == "finished"
    t.undo()
    assert t.s["status"] == "playing" and t.game and t.game.status == PLAYING
    # Survives a save/load round trip mid-match.
    t2 = Tournament(t.to_dict(), lambda r, n: (ROUND, 1), PARS)
    assert t2.game.current() == t.game.current()


def test_distances_from_flag_colors(tmp_path):
    store = Store(tmp_path)
    # Defaults: hole 1 red, 2 white, 3 yellow, 4 blue.
    assert store.distance(2, 3) == 6.1 == store.distance(3, 2)
    assert store.distance(4, 1) == 2.4
    assert store.distance_text(2.6) == "2.6 m · 8′6″"
    store.update_settings({"units": "imperial", "distances": {"white-red": 3.0}})
    assert store.distance(1, 2) == 3.0
    assert store.distance_text(2.6, spoken=True) == "8 feet 6"


def test_rounds_get_longer_through_the_bracket(tmp_path):
    store = Store(tmp_path)
    tiers = store.difficulty_tiers()
    # Chaining four flags leaves out two opposite legs, so there are 3 lengths.
    assert [round(t[0]["length_m"], 1) for t in tiers] == [12.8, 13.4, 16.4]
    lengths = [store.course_length(store.course_for_round(r, 3)["legs"]) for r in range(3)]
    assert lengths == sorted(lengths) and lengths[0] == 12.8 and lengths[-1] == 16.4
    assert store.course_length(store.course_for_round(0, 1)["legs"]) == 16.4  # lone final


def test_both_players_enter_then_leg_is_scored():
    g, (a, b) = match("Ann", "Bob")
    ev = g.enter(b, 2)
    assert ev[0].kind == "entered" and g.s["step"] == 0
    assert g.current()["entered"] == {a: False, b: True}
    g.enter(b, 3)                       # Bob corrects his count before Ann enters
    ev = g.enter(a, 2)
    assert ev[0].kind == "leg" and ev[0].data["winner"] == a
    assert g.s["scores"][a][0] == 2 and g.s["scores"][b][0] == 3
    assert g.s["step"] == 1
    with pytest.raises(GameError):
        g.enter(a, 2, step=0)           # stale phone
    with pytest.raises(GameError):
        g.enter(a, 99)


def test_concede_hole():
    g, (a, b) = match("Ann", "Bob")
    g.enter(a, 2)
    ev = g.concede(b)                   # Bob gives Ann the leg
    assert ev[0].data == {"step": 0, "winner": a, "conceded_by": b}
    r = g.match_result()
    assert r["text"] == "1 UP" and r["running"][0]["conceded_by"] == b
    assert g.s["scores"][b][0] is None
    g.undo()
    assert g.s["step"] == 0 and g.current()["entered"][a]


def test_join_code_and_sessions_expire_after_24h(tmp_path):
    from app.access import Access
    acc = Access(tmp_path)
    t0 = acc.code_created
    code = acc.current_code(t0 + 10)
    assert acc.code_ok(code.lower(), t0 + 10)          # case doesn't matter
    assert not acc.code_ok("WRONG1", t0 + 10)
    token = acc.new_session("p1", now=t0)
    assert acc.player_for(token, t0 + 23 * 3600) == "p1"
    assert acc.player_for(token, t0 + 24 * 3600) is None  # session expired
    assert not acc.code_ok(code, t0 + 24 * 3600 + 1)     # code rotated
    assert Access(tmp_path).code == acc.code             # survives a restart


def test_honor_coin_toss_then_last_hole_winner_keeps_it():
    g, (a, b) = match("Ann", "Ben")
    cur = g.current()
    assert cur["honor_id"] in (a, b) and cur["coin_toss"]
    assert cur["order"][0] == cur["honor_id"]
    g.s["honor"] = a                       # pretend Ann won the toss
    putt(g, 3, 2)                          # Ben wins hole 1
    cur = g.current()
    assert cur["honor_id"] == b and not cur["coin_toss"]
    assert cur["player"] == "Ben and Ann"
    putt(g, 2, 2)                          # halved: Ben keeps the honor
    assert g.current()["honor_id"] == b
    g.concede(b, g.current()["step"])      # Ben concedes, Ann wins
    assert g.current()["honor_id"] == a
    g.undo()
    assert g.current()["honor_id"] == b
