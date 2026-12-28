import json
import time

import pytest

from test_e2e import c  # noqa: F401 (sets up the temp database first)
from app import db, decks, main


@pytest.fixture
def uid():
    u = db.x("INSERT INTO users(name, username, token) VALUES('Dee', 'dee', 'x')")
    for rid in (1003, 1004):
        c.post(f"/api/users/{u}/collection/{rid}")
        c.get(f"/api/users/{u}/release/{rid}")
    db.x("DELETE FROM track_meta WHERE release_id IN (1003, 1004)")
    yield u
    db.x("DELETE FROM track_meta WHERE release_id IN (1003, 1004)")
    c.delete(f"/api/users/{u}")


class Helper:
    def __init__(self, uid, name="h1"):
        self.uid, self.name, self.t = uid, name, 0.0
        self.lifts, self.found, self.learned = [0, 0], [None, None], [0, 0]

    def post(self, *readings, status=None):
        return c.post(f"/api/users/{self.uid}/decks/readings", json={"helper": self.name, "status": status, "readings": list(readings),
                      "lifts": self.lifts, "found": self.found, "learned": self.learned})

    def play(self, seconds, one=None, two=None, offset=None, watched=True):
        deck = lambda b: {"db": -20 if b else -90, "bpm": b, "sure": 0.9 if b else 0}
        for _ in range(int(seconds * 5)):
            self.t += 0.2
            if watched:
                decks.room(self.uid).watched_at = time.time()
            r = self.post({"t": round(self.t, 2), "decks": [deck(one), deck(two)], "offset": offset, "diff": None, "moving": False})
            assert r.status_code == 200, r.text
        return r.json()


def do(uid, what, **k):
    return c.post(f"/api/users/{uid}/decks/do", json={"do": what, **k})


def test_measure_save_and_undo(uid):
    h = Helper(uid)
    main.set_meta(1003, "A1", None, bpm="124.5", bpm_src="recco", bpm_ok=0, mkey="8A", key_src="recco", key_ok=0)
    assert do(uid, "load", release_id=1003, position="A1").status_code == 200
    got = h.play(7, one=124.1)
    s = c.get(f"/api/users/{uid}/decks").json()
    assert s["helper"] and s["decks"][0]["steady"] == 124.1 and got["decks"][0] == {"key": [1003, "A1"], "reset": False}
    assert do(uid, "save").status_code == 409, "never without reset"
    do(uid, "reset", value=True)
    assert do(uid, "save").status_code == 409, "measures again from when reset went on"
    h.play(6.2, one=124.1)
    s = do(uid, "save").json()["decks"][0]
    assert s["track"]["bpm"] == "124.1" and s["track"]["bpm_ok"] and "The scan had 124.5" in s["note"]
    assert not db.q1("SELECT key_ok FROM track_meta WHERE release_id=1003 AND position='A1'")["key_ok"]
    s = do(uid, "undo").json()["decks"][0]
    assert s["track"]["bpm"] == "124.5" and not s["track"]["bpm_ok"]


def test_auto_save_is_careful(uid):
    h = Helper(uid)
    do(uid, "auto", value=True)
    bpm = lambda: (db.q1("SELECT bpm, bpm_ok FROM track_meta WHERE release_id=1003 AND position='A1'") or {"bpm": None, "bpm_ok": 0})
    main.set_meta(1003, "A1", None, bpm="62", bpm_src="recco", bpm_ok=0)
    do(uid, "load", release_id=1003, position="A1")
    h.play(7, one=124.1)
    assert bpm()["bpm"] == "62", "reset isn't on"
    do(uid, "reset", value=True)
    h.play(7, one=124.1)
    s = c.get(f"/api/users/{uid}/decks").json()["decks"][0]
    assert bpm()["bpm"] == "62" and "press Half" in s["hint"], "a scan at half speed needs a person"
    do(uid, "times", value=0.5)
    h.play(0.4, one=124.1)
    assert bpm() == {"bpm": "62", "bpm_ok": 1} or bpm()["bpm_ok"]
    n = db.q1("SELECT COUNT(*) n FROM meta_log WHERE release_id=1003")["n"]
    h.play(8, one=126)
    assert db.q1("SELECT COUNT(*) n FROM meta_log WHERE release_id=1003")["n"] == n, "never changes a confirmed BPM"


def test_nobody_watching_unticks_reset_and_stops_saving(uid):
    h = Helper(uid)
    do(uid, "auto", value=True)
    do(uid, "load", release_id=1003, position="A1")
    do(uid, "reset", value=True)
    decks.room(uid).watched_at = time.time() - 10
    assert h.play(7, one=120, watched=False)["active"] is False
    assert not db.q1("SELECT 1 FROM track_meta WHERE release_id=1003 AND bpm IS NOT NULL")
    decks.room(uid).watched_at = time.time() - 30
    h.play(0.2, one=120, watched=False)
    assert not c.get(f"/api/users/{uid}/decks").json()["decks"][0]["reset"]


def test_lifting_the_needle_and_cueing(uid):
    h = Helper(uid)
    h.found[0] = {"known": [1003, "A1"], "pitch": 0}
    h.play(1, one=124)
    d = lambda: c.get(f"/api/users/{uid}/decks").json()["decks"][0]
    assert d()["track"]["position"] == "A1" and d()["note"] == "Recognized it."
    do(uid, "clear")
    h.found[0] = {"known": [1003, "A1"], "pitch": 0.5}
    h.play(1, one=124)
    assert d()["track"] is None, "you said it isn't that one"
    do(uid, "load", release_id=1003, position="A1")
    do(uid, "cue", release_id=1004, position="A1")
    assert d()["track"]["release_id"] == 1003 and d()["cued"]["release_id"] == 1004
    h.lifts[0], h.found[0] = 1, None
    h.play(0.2)
    assert d()["track"]["release_id"] == 1004 and not d()["cued"] and d()["speed"] is None
    h.lifts[0] = 2
    h.play(0.2)
    assert d()["track"] is None and d()["last"]["release_id"] == 1004
    do(uid, "cue", release_id=1003, position="A1")
    assert d()["track"]["release_id"] == 1003, "a silent deck gets it right away"
    # a restarted helper counts from zero: that isn't a lift
    decks.room(uid).helper_at = 0
    Helper(uid, "h2").play(0.2)
    assert d()["track"]["release_id"] == 1003
    assert h.post().status_code == 409, "one helper at a time"


def test_shazam_answers(uid):
    h = Helper(uid)
    t = next(t for t in c.get(f"/api/users/{uid}/tracks").json()["tracks"] if t["release_id"] == 1003)
    h.found[1] = {"shazam": {"title": t["title"] + " (2009 Remaster)", "artist": t["artist"]}}
    h.play(0.2, two=120)
    d = c.get(f"/api/users/{uid}/decks").json()["decks"][1]
    assert any(p["release_id"] == 1003 for p in d["pick"]) and "Is this it?" in d["note"]
    h.found[1] = {"shazam": {"title": "I Want Your Love", "artist": "Norma White"}}
    h.play(0.2, two=120)
    d = c.get(f"/api/users/{uid}/decks").json()["decks"][1]
    assert not d["pick"] and d["unknown"] == "Norma White I Want Your Love"


def row(rid, bpm, ok=1, key="8A", styles=("House",), **k):
    return {"release_id": rid, "position": "A1", "title": f"T{rid}", "artist": "A", "record": "R", "bpm": bpm, "bpm_ok": ok, "key": key, "styles": list(styles), **k}


def test_matches():
    rows = [row(1, "124"), row(2, "126", 0), row(3, "118"), row(4, "62", 0), row(5, "140"), row(6, None), row(7, "125.5"), row(8, "61.5", styles=["Dub"])]
    got = {t["release_id"]: t for t in decks.matches(rows, 124.0, reach=8, skip=1)}
    assert [t["release_id"] for t in decks.matches(rows, 124.0, reach=8, skip=1)] == [7, 3, 2, 4], "confirmed, then scanned, then doubtful"
    assert got[7]["pct"] == -1.2 and got[3]["pct"] == 5.1
    assert got[4]["tier"] == 2 and got[4]["suggest"] == "124" and got[4]["pct"] == 0
    assert got[7]["shift"] == 0 and got[3]["shift"] == 1, "a record pitched up 5% sounds about a semitone higher"
    both = {t["release_id"]: t for t in decks.matches(rows, 124.0, reach=8, octave=True)}
    assert both[8]["times"] == 2 and both[8]["pct"] == 0.8 and 5 not in both


def test_target_follows_the_pitch():
    d = {**decks.blank_deck(), "speed": 127.7}
    bpm, source, moved = decks.target(d, {"bpm": "124"})
    assert (bpm, source) == (127.7, "deck") and 0.4 < moved < 0.6
    assert decks.target({**d, "reset": True}, {"bpm": "124"})[2] == 0
    assert decks.target({**d, "speed": 62.0}, {"bpm": "124"})[0] == 124, "counted at half speed"
    assert decks.target(d, None)[:2] == (127.7, "deck") and decks.target(decks.blank_deck(), {"bpm": "124"})[:2] == (124.0, "file")
    assert decks.target(decks.blank_deck(), None)[0] is None


def test_match_endpoint_and_prefs(uid):
    main.set_meta(1003, "A1", None, bpm="124", bpm_src="deck", bpm_ok=1, mkey="8A", key_src="recco", key_ok=0)
    main.set_meta(1004, "A1", None, bpm="125", bpm_src="recco", bpm_ok=0, mkey="9A", key_src="recco", key_ok=0)
    assert c.get(f"/api/users/{uid}/decks/match").json()["bpm"] is None
    do(uid, "load", release_id=1003, position="A1")
    m = c.get(f"/api/users/{uid}/decks/match").json()
    assert m["from"] == "file" and [t["release_id"] for t in m["tracks"]] == [1004] and m["tracks"][0]["pct"] == -0.8
    do(uid, "range", value=0.1), do(uid, "range", value=4)
    decks.ROOMS.pop(uid)
    assert c.get(f"/api/users/{uid}/decks").json()["prefs"]["range"] == 4, "remembered"


def test_replay_and_bad_input(uid):
    h = Helper(uid)
    h.play(2, 120, 120, offset=12.5)
    assert len(c.get(f"/api/users/{uid}/decks/take").json()) == 10
    do(uid, "fresh")
    assert c.get(f"/api/users/{uid}/decks/take").json() == []
    assert do(uid, "explode").status_code == 400 and do(uid, "load", release_id=1003, position="Z9").status_code == 404
    assert c.get("/api/users/99999/decks").status_code == 404
    assert "/// script" in c.get("/decks/record_hole_decks.py").text
    h.post(status="Can't find the DJM-450.")
    assert c.get(f"/api/users/{uid}/decks").json()["status"] == "Can't find the DJM-450."


def test_state_is_plain_json(uid):
    json.dumps(c.get(f"/api/users/{uid}/decks").json())
