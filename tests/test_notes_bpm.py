import pytest

from test_e2e import c, wait  # noqa: F401 (sets up the temp database first)
from test_fixes import scan, uid  # noqa: F401
from test_recco import RES
from app import analyze, attention, db, notes_bpm


def rel(notes="", *tracks):
    return {"notes": notes, "tracklist": [{"position": p, "title": t, "type_": "track"} for p, t in tracks]}


AB = (("A1", "Hold Tight"), ("A2", "Shelter"), ("B1", "One Night"))
SIDES = (("A", "Main Mix"), ("B", "Dub Mix"))


@pytest.mark.parametrize("notes,tracks,want", [
    ("A1: 118 BPM\nA2: 122.5 bpm\nB1 - 124BPM", AB, {"A1": 118, "A2": 122.5, "B1": 124}),
    ("BPM: A1 118, A2 122, B1 124", AB, {"A1": 118, "A2": 122, "B1": 124}),
    ("BPM's:\nA1 118\nA2 122\n\nB1 1984", AB, {"A1": 118, "A2": 122}),
    ("118 BPM (A1), 122 BPM (A2)", AB, {"A1": 118, "A2": 122}),
    ("Hold Tight = 118 BPM. Shelter = 122 BPM", AB, {"A1": 118, "A2": 122}),
    ("[b]A1[/b] 118 B.P.M.", AB, {"A1": 118}),
    ("A1 80/160 BPM", AB, {"A1": 160}),
    ("Side A: 118 BPM\nSide B: 120 BPM", SIDES, {"A": 118, "B": 120}),
    ("A: 118 BPM / B: 120 BPM", SIDES, {"A": 118, "B": 120}),
    ("Runs at 126 bpm.", (("A", "Song"),), {"A": 126}),
    # not clear enough, or not a BPM
    ("118/124 BPM", SIDES, {}),
    ("Runs at 126 bpm.", AB, {}),
    ("A great 120 BPM tool", SIDES, {}),
    ("A1 118 BPM\nA1 124 BPM", AB, {}),
    ("BPM: A1 6:40, A2 7:10", AB, {}),
    ("A1 plays at 45 rpm. Cat. 1200 BPM", AB, {}),
    ("Released on BPM Records in 1994. A1 recorded in 98", AB, {}),
    ("A1, A2 and B1 all 120 BPM", AB, {}),
    ("Hold Tight (Dub) 118 BPM", AB, {}),
    ("A1 118", AB, {}),
])
def test_reads_only_what_is_clear(notes, tracks, want):
    assert notes_bpm.find(rel(notes, *tracks)) == want


def test_track_titles():
    assert notes_bpm.find(rel("", ("A1", "Jam (118 BPM)"), ("A2", "BPM 124 Tool"), ("B1", "124 Steps"), ("B2", "From 90 BPM To 120 BPM"))) == {"A1": 118, "A2": 124}


@pytest.fixture
def noted(uid, scan):  # noqa: F811
    c.get(f"/api/users/{uid}/release/1003")
    old = db.cache_get("release:1003")
    pos = [t["position"] for t in old["tracklist"]][:2]
    db.cache_put("release:1003", {**old, "notes": f"{pos[0]}: 118 BPM\n{pos[1]}: 121 BPM"})
    yield uid, pos
    db.cache_put("release:1003", old)


def test_fills_gaps_and_flags_what_differs(noted):
    uid, (a, b) = noted
    c.post(f"/api/users/{uid}/meta/1003?pos={a}", json={"bpm": "118.4", "key": ""})
    out = c.post(f"/api/users/{uid}/discogs-bpms").json()
    assert (out["tracks"], out["filled"], out["agree"], out["differ"], out["mention"]) == (2, 1, 1, 0, 1)
    m = c.get("/api/meta/1003", params={"pos": b}).json()
    assert (m["bpm"], m["bpm_src"], m["bpm_ok"]) == ("121", "notes", False) and "1003" in m["src_url"]
    assert c.post(f"/api/users/{uid}/discogs-bpms").json()["filled"] == 0
    db.x("UPDATE track_meta SET bpm='60.5', bpm_src='apple' WHERE release_id=1003 AND position=?", (b,))
    got = next(t for t in c.get(f"/api/users/{uid}/attention").json()["check"] if t["release_id"] == 1003 and t["position"] == b)
    assert got["suggest"] == "121" and "Discogs page" in got["why"]
    assert attention.find([]) ["check"] == []


def test_looking_up_a_track_uses_it_and_still_finds_the_key(noted, monkeypatch):
    uid, (a, b) = noted
    monkeypatch.setattr(analyze, "analyze_track", lambda *x, **k: RES)
    out = wait(c.post(f"/api/users/{uid}/meta/1003/analyze?pos={a}", json={}).json())
    assert out["analysis"]["source"] == "notes" and out["analysis"]["bpm"] == 118 and out["meta"]["bpm"] == "118" and out["meta"]["key"] == RES["key"]
    assert out["meta"]["bpm_src"] == "notes" and "Discogs" in out["meta"]["src_title"]
    monkeypatch.setattr(analyze, "analyze_track", lambda *x, **k: 1 / 0)
    out = wait(c.post(f"/api/users/{uid}/meta/1003/analyze?pos={b}", json={}).json())
    assert out["meta"]["bpm"] == "121" and out["analysis"]["key"] is None, "the BPM is kept even if nothing has the key"
