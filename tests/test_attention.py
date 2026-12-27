import pytest

from test_e2e import c  # noqa: F401 (sets up the temp database first)
from app import attention as A, db, main


@pytest.mark.parametrize("bpm,others,styles,copies,alt,want", [
    (144, [72, 74, 70], ["Pop Rock"], [], None, "72"),          # the rest of the record
    (62, [124, 125, 123], ["House"], [], 124, "124"),
    (144, [], ["Folk Rock", "Country Rock"], [], None, "72"),   # The Weight, by style
    (143.9, [110, 95], ["Classic Rock", "Folk Rock"], [], None, "72"),
    (170, [], ["House"], [], 85, None),                         # neither value suits house: ask, don't suggest
    (240, [], ["House"], [], 120, "120"),
    (120, [], ["House"], [60.2], None, "60.2"),                 # another copy
    (124, [], ["House"], [118], None, "118"),
])
def test_doubtful(bpm, others, styles, copies, alt, want):
    why, fix = A.doubt(bpm, others, styles, copies, alt)
    assert why and fix == want


@pytest.mark.parametrize("bpm,others,styles,alt", [
    (174, [172, 175], ["Drum n Bass"], 87), (177, [], ["Punk"], 88.5), (75, [90, 82], ["Dub"], 150), (172, [], ["Downtempo", "Jungle"], 86), (122, [61, 124, 95], ["House"], None),
    (124, [], [], None), (118, [120], ["Disco", "Soul"], None), (124, [118, 130, 90], ["Deep House"], None)])
def test_fine(bpm, others, styles, alt):
    assert A.doubt(bpm, others, styles, [], alt) is None


def test_the_list_and_fixing_it():
    uid = db.x("INSERT INTO users(name, username, token) VALUES('Att', 'att', 'x')")
    for rid in (1003, 1004):
        c.post(f"/api/users/{uid}/collection/{rid}")
        c.get(f"/api/users/{uid}/release/{rid}")
    db.x("DELETE FROM track_meta WHERE release_id IN (1003, 1004)")
    d = c.get(f"/api/users/{uid}/attention").json()
    assert not d["check"] and sum(len(r["tracks"]) for r in d["no_bpm"]) == d["tracks"] and d["with_bpm"] == 0
    main.set_meta(1003, "A1", None, bpm="250", bpm_src="recco", bpm_ok=0, mkey="8A", key_src="recco", key_ok=0)
    main.set_meta(1004, "A1", None, bpm="124", bpm_src="deck", bpm_ok=1)
    d = c.get(f"/api/users/{uid}/attention").json()
    assert [(t["release_id"], t["position"]) for t in d["check"]] == [(1003, "A1")] and [r["release_id"] for r in d["no_key"]] == [1004]
    m = c.post(f"/api/users/{uid}/meta/1003?pos=A1", json={"confirm_bpm": True}).json()
    assert m["bpm_ok"] and not m["key_ok"], "keeping a BPM says nothing about the key"
    assert not c.get(f"/api/users/{uid}/attention").json()["check"]
    db.x("DELETE FROM track_meta WHERE release_id IN (1003, 1004)")
    c.delete(f"/api/users/{uid}")
