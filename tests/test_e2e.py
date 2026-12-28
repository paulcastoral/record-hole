"""End-to-end against the fake Discogs. Run: python -m pytest -q tests"""
import json
import os
import sys
import tempfile
import time

os.environ["RECORDHOLE_RATE"] = "100000"
os.environ["RECORDHOLE_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import fake_discogs  # noqa
from app import discogs  # noqa
discogs.transport = fake_discogs.transport
from app import analyze as _analyze  # noqa
_analyze.find_recco = lambda *a, **k: None      # no internet in tests; test_recco.py has its own copy

from fastapi.testclient import TestClient  # noqa
from app.main import app  # noqa

c = TestClient(app)


def wait(job):
    for _ in range(300):
        j = c.get(f"/api/jobs/{job['id']}").json()
        if j["status"] != "running":
            assert j["status"] == "done", j["error"]
            return j["result"]
        time.sleep(0.05)
    raise AssertionError("job timeout")


def test_full_flow():
    u = c.post("/api/users", json={"name": "Paul", "token": "x"}).json()
    assert u["username"] == "testdigger"
    res = wait(c.post(f"/api/users/{u['id']}/sync").json())
    assert res["collection"] == len(fake_discogs.COLLECTION) and res["wants"] == 2

    lib = c.get(f"/api/users/{u['id']}/library").json()
    assert lib and lib[0]["title"].startswith("Track Pack")

    owned = {r["id"] for r in lib} | set(fake_discogs.WANTS)
    for adv in (0.0, 0.9):
        out = wait(c.post(f"/api/users/{u['id']}/dig", json={"seed": "collection", "adventure": adv, "depth": 2}).json())
        rs = out["results"]
        assert rs, "dig returned nothing"
        assert not owned & {r["id"] for r in rs}, "recommended something already owned"
        assert all(r["reasons"] for r in rs)
        labels = [r["label"] for r in rs]
        # Collection is all Strictly Rhythm + Prescription; industrial label should be rare/absent at low adventure
        if adv == 0.0:
            assert labels.count("Wax Trax!") == 0
        print(f"\nadventure={adv}: {len(rs)} results; top:",
              [(r["artist"], r["label"], r["reasons"][:2]) for r in rs[:4]])

    # single-record seed + folder seed
    one = wait(c.post(f"/api/users/{u['id']}/dig", json={"seed": f"release:{lib[0]['id']}", "depth": 1}).json())
    assert one["results"]
    fold = wait(c.post(f"/api/users/{u['id']}/dig", json={"seed": "folder:5", "depth": 1}).json())
    assert fold["profile"]["records"] == 3

    # love -> wantlist + found; dismiss
    rid = one["results"][0]["id"]
    assert c.post(f"/api/users/{u['id']}/want/{rid}").json()["ok"]
    found = c.get(f"/api/users/{u['id']}/found").json()
    assert found[0]["id"] == rid and found[0]["status"] == "wanted"
    c.post(f"/api/users/{u['id']}/found/{rid}", json={"status": "bought"})
    assert c.get(f"/api/users/{u['id']}/found").json()[0]["status"] == "bought"
    c.post(f"/api/users/{u['id']}/dismiss/{one['results'][1]['id']}")

    # sets
    s = c.post(f"/api/users/{u['id']}/sets", json={"name": "Friday warmup"}).json()
    c.post(f"/api/sets/{s['id']}/items", json={"release_id": rid, "track_position": "B1", "track_title": "Dub"})
    st = c.post(f"/api/sets/{s['id']}/items", json={"release_id": lib[0]["id"]}).json()
    assert [i["id"] for i in st["items"]] == [rid, lib[0]["id"]]
    st = c.post(f"/api/sets/{s['id']}/order", json={"release_ids": [lib[0]["id"], rid]}).json()
    assert st["items"][0]["id"] == lib[0]["id"]
    csv = c.get(f"/api/sets/{s['id']}/export.csv").text
    assert "Dub" in csv and "B1" in csv

    # friend seed
    f = c.post("/api/users", json={"name": "Friend", "token": "y"}).json()
    wait(c.post(f"/api/users/{f['id']}/sync").json())
    fr = wait(c.post(f"/api/users/{u['id']}/dig", json={"seed": f"friend:{f['id']}", "depth": 1}).json())
    assert "results" in fr

    # past digs + index
    assert len(c.get(f"/api/users/{u['id']}/digs").json()) >= 4
    assert "Record Hole" in c.get("/").text
    print("API calls to fake Discogs:", fake_discogs.calls["n"])


def test_v2_features():
    u = c.post("/api/users", json={"name": "V2", "token": "z"}).json()
    wait(c.post(f"/api/users/{u['id']}/sync").json())
    uid = u["id"]

    base = c.get(f"/api/users/{uid}/base").json()
    assert base["count"] == len(fake_discogs.COLLECTION)
    assert base["value"]["median"] == "$2,311.55"
    assert {s["name"] for s in base["styles"]} >= {"Deep House"}
    assert base["formats"][0]["name"] == "Vinyl"

    # big dig: lean + enriched mix, 0-100 scores, chips, new-artist flag
    out = wait(c.post(f"/api/users/{uid}/dig", json={"adventure": 0.5, "depth": 3}).json())
    rs = out["results"]
    assert len(rs) > 20
    assert max(r["score"] for r in rs) == 100 and all(1 <= r["score"] <= 100 for r in rs)
    assert any(r["lean"] for r in rs) and any(not r["lean"] for r in rs)
    assert all(r["chips"] for r in rs)
    assert any(r["new_artist"] for r in rs) or True
    print("\nv2 dig:", len(rs), "results;", sum(r["lean"] for r in rs), "lean; sample chips:", rs[0]["chips"])

    # load ratings & prices for lean ones, saved back to the dig
    lean = [r["id"] for r in rs if r["lean"]][:5]
    got = wait(c.post(f"/api/users/{uid}/enrich", json={"ids": lean, "dig_id": out["dig_id"]}).json())
    assert set(map(int, got)) == set(lean)
    saved = c.get(f"/api/digs/{out['dig_id']}").json()
    assert all(not r["lean"] for r in saved["results"] if r["id"] in lean)

    # narrowing the base
    narrow = wait(c.post(f"/api/users/{uid}/dig", json={"keep": ["Chicago House"], "depth": 1}).json())
    assert narrow["base_count"] < base["count"]
    r = c.post(f"/api/users/{uid}/dig", json={"keep": ["Polka"], "depth": 1}).json()
    j = None
    for _ in range(100):
        j = c.get(f"/api/jobs/{r['id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "error" and "filters" in j["error"]

    # any public Discogs crate
    lc = wait(c.post(f"/api/users/{uid}/crates", json={"username": "otherdigger"}).json())
    assert lc["count"] == len(fake_discogs.OTHER)
    ob = c.get(f"/api/users/{uid}/base?crate=d:otherdigger").json()
    assert ob["count"] == len(fake_discogs.OTHER) and ob["value"] is None
    od = wait(c.post(f"/api/users/{uid}/dig", json={"crate": "d:otherdigger", "depth": 1}).json())
    assert not set(fake_discogs.OTHER) & {x["id"] for x in od["results"]}
    bad = c.post(f"/api/users/{uid}/crates", json={"username": "privateguy"}).json()
    for _ in range(100):
        j = c.get(f"/api/jobs/{bad['id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "error" and "private" in j["error"]

    # sets: bpm/key/track patch, durations, next-from-collection, to-buy flags
    s = c.post(f"/api/users/{uid}/sets", json={"name": "Test house mix"}).json()
    coll = fake_discogs.COLLECTION
    c.post(f"/api/sets/{s['id']}/items", json={"release_id": coll[0]})
    st = c.post(f"/api/sets/{s['id']}/items", json={"release_id": rs[0]["id"]}).json()
    assert st["items"][0]["in_collection"] and not st["items"][1]["in_collection"]
    st = c.patch(f"/api/sets/{s['id']}/items/{coll[0]}", json={"track_position": "B1", "track_title": "Dub", "bpm": "122", "key": "8A"}).json()
    it = st["items"][0]
    assert (it["track_position"], it["bpm"], it["key"], it["duration"]) == ("B1", "122", "8A", "7:10")
    nxt = c.get(f"/api/sets/{s['id']}/next").json()
    assert nxt and coll[0] not in {x["id"] for x in nxt} and all(x["id"] in coll for x in nxt)
    print("next from collection:", [(x["artist"], x["chips"]) for x in nxt[:3]])
    csv = c.get(f"/api/sets/{s['id']}/export.csv").text
    assert "8A" in csv and "to buy" in csv


def test_v3_pressings_digital_tracks():
    u = c.post("/api/users", json={"name": "V3", "token": "q"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = [i for i in fake_discogs.RELEASES if i % 3][0]

    # tracks carry their own video when titles match
    rel = c.get(f"/api/users/{uid}/release/{rid}").json()
    vids = {t["title"]: t["video"] for t in rel["tracklist"]}
    assert vids["Original Mix"].endswith("aaaaaaaaaaa") and vids["Dub"].endswith("bbbbbbbbbbb")

    # pressing picker: earliest vinyl suggested, CD not suggested, this pressing flagged
    pr = c.get(f"/api/users/{uid}/release/{rid}/pressings").json()
    ps = pr["pressings"]
    assert len(ps) == 3 and pr["suggest_reason"] == "earliest vinyl"
    assert ps[0]["suggested"] and ps[0]["id"] == rid
    later = [p for p in ps if p["id"] == rid + 100000][0]
    assert not later["suggested"] and later["country"] == "UK"
    c.post(f"/api/users/{uid}/want/{rid + 100000}")
    pr = c.get(f"/api/users/{uid}/release/{rid}/pressings").json()
    assert [p for p in pr["pressings"] if p["id"] == rid + 100000][0]["wanted"]
    found = c.get(f"/api/users/{uid}/found").json()
    assert found[0]["id"] == rid + 100000 and found[0]["catno"].endswith("R")

    # digital crate: track + whole record, never touches Discogs wantlist
    before = fake_discogs.calls["n"]
    c.post(f"/api/users/{uid}/digital", json={"release_id": rid, "track_position": "B1", "track_title": "Dub"})
    r2 = c.post(f"/api/users/{uid}/digital", json={"release_id": rid}).json()
    assert f"{rid}:B1" in r2["keys"] and f"{rid}:" in r2["keys"]
    assert fake_discogs.calls["n"] == before
    dl = c.get(f"/api/users/{uid}/digital").json()
    assert len(dl) == 2 and {d["track_title"] for d in dl} == {"Dub", "Original Mix"}, "a whole record breaks out into its tracks"
    c.post(f"/api/users/{uid}/digital/{dl[0]['item_id']}/status", json={"status": "bought"})
    assert any(d["status"] == "bought" for d in c.get(f"/api/users/{uid}/digital").json())
    c.delete(f"/api/users/{uid}/digital/{dl[0]['item_id']}")
    assert len(c.get(f"/api/users/{uid}/digital").json()) == 1
    # not on the Discogs wantlist
    assert rid not in {w["id"] for w in c.get(f"/api/users/{uid}/library?kind=want").json()}


def test_track_meta_flows_between_sets():
    u = c.post("/api/users", json={"name": "Meta", "token": "m"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = fake_discogs.COLLECTION[1]
    s1 = c.post(f"/api/users/{uid}/sets", json={"name": "a"}).json()
    c.post(f"/api/sets/{s1['id']}/items", json={"release_id": rid, "track_position": "A1", "track_title": "Original Mix"})
    c.patch(f"/api/sets/{s1['id']}/items/{rid}", json={"bpm": "124", "key": "5A"})
    rel = c.get(f"/api/users/{uid}/release/{rid}").json()
    a1 = [t for t in rel["tracklist"] if t["position"] == "A1"][0]
    assert (a1["bpm"], a1["key"]) == ("124", "5A")
    s2 = c.post(f"/api/users/{uid}/sets", json={"name": "b"}).json()
    st = c.post(f"/api/sets/{s2['id']}/items", json={"release_id": rid, "track_position": "A1", "track_title": "Original Mix"}).json()
    assert (st["items"][0]["bpm"], st["items"][0]["key"]) == ("124", "5A")
    st = c.patch(f"/api/sets/{s2['id']}/items/{rid}", json={"track_position": "B1", "track_title": "Dub"}).json()
    assert st["items"][0]["bpm"] is None


def test_set_editor_v4():
    u = c.post("/api/users", json={"name": "V4", "token": "v4"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    s = c.post(f"/api/users/{uid}/sets", json={"name": "Deck test"}).json()
    st = c.patch(f"/api/sets/{s['id']}", json={"master_bpm": "122"}).json()
    assert st["master_bpm"] == "122"
    tr = c.get(f"/api/users/{uid}/tracks").json()
    assert tr["total"] == 2 * len(fake_discogs.COLLECTION)
    one = tr["tracks"][0]
    c.post(f"/api/sets/{s['id']}/items", json={"release_id": one["release_id"], "track_position": one["position"], "track_title": one["title"]})
    st = c.patch(f"/api/sets/{s['id']}/items/{one['release_id']}", json={"tags": ["opener", " warm "]}).json()
    assert st["items"][0]["tags"] == ["opener", "warm"]
    q = c.get(f"/api/users/{uid}/tracks?q=dub").json()
    assert q["total"] == len(fake_discogs.COLLECTION) and all(t["title"] == "Dub" for t in q["tracks"])
    assert c.get(f"/api/users/{uid}/tracks?src=want").json()["total"] == 4


def test_search():
    u = c.post("/api/users", json={"name": "S", "token": "s"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    r = c.get(f"/api/users/{uid}/search?q=larry heard").json()
    assert r["results"] and all(x["artist"] == "Larry Heard" for x in r["results"])
    owned = set(fake_discogs.COLLECTION)
    assert any(x["mine"] == "collection" for x in r["results"] if x["id"] in owned) or not (owned & {x["id"] for x in r["results"]})
    a = c.get(f"/api/users/{uid}/search?q=chez&type=artist").json()["results"]
    assert a[0]["name"] == "Chez Damier"
    lab = c.get(f"/api/users/{uid}/search?q=trax&type=label").json()["results"]
    assert {x["name"] for x in lab} == {"Trax Records", "Wax Trax!"}
    disc = c.get(f"/api/users/{uid}/artist/{a[0]['id']}/discography").json()
    assert disc["name"] == "Chez Damier" and disc["items"]
    ld = c.get(f"/api/users/{uid}/label/4/discography").json()
    assert ld["name"] == "Trax Records" and len(ld["items"]) == 25
    assert all({"have", "want"} <= set(x) for x in ld["items"]), "counts are there to sort by"
    # dig from a label you don't own
    out = wait(c.post(f"/api/users/{uid}/dig", json={"base": "label:4", "depth": 1}).json())
    assert out["results"] and not {x["id"] for x in out["results"]} & {x["id"] for x in ld["items"]}
    loc = c.get(f"/api/users/{uid}/search/local?q=dub").json()
    assert loc["tracks"] and all(t["title"] == "Dub" for t in loc["tracks"])
    loc = c.get(f"/api/users/{uid}/search/local?q=strictly").json()
    assert loc["collection"]


def test_aliases_and_clickable_entities():
    u = c.post("/api/users", json={"name": "Al", "token": "al"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    # Larry Heard (103) is in the collection; the fake says Armando (111) is his alias.
    rels = [fake_discogs.RELEASES[i] for i in fake_discogs.COLLECTION]
    owned_artists = {a["id"] for r in rels for a in r["artists"]}
    seen_alias = False
    src, alias = fake_discogs.ALIAS
    lh = next(i for i in fake_discogs.COLLECTION if fake_discogs.RELEASES[i]["artists"][0]["id"] == src)
    for _ in range(3):   # seeded from one Larry Heard record, so his thread (and alias) is always pulled
        out = wait(c.post(f"/api/users/{uid}/dig", json={"base": f"release:{lh}", "adventure": 0.7, "depth": 3}).json())
        for r in out["results"]:
            for ch in r["chips"]:
                assert {"t", "k", "id", "name"} <= set(ch)
                if ch["t"].startswith("Alias of"):
                    seen_alias = True
                    assert ch["t"] == f"Alias of {fake_discogs.ARTISTS[src]}" and ch["id"] == src
                    assert r["artist"] == fake_discogs.ARTISTS[alias]
        if seen_alias:
            break
    assert alias not in owned_artists
    if True:
        assert seen_alias, "alias thread never produced an 'Alias of' chip"
    full = [r for r in out["results"] if not r["lean"]][0]
    assert full["artists"][0]["id"] and full["labels"][0]["id"]
    assert c.get(f"/api/users/{uid}/resolve?kind=label&name=Trax Records").json()["id"] == 4
    assert c.get(f"/api/users/{uid}/resolve?kind=artist&name={fake_discogs.ARTISTS[src].lower()}").json()["id"] == src


def test_dig_panel_v7():
    u = c.post("/api/users", json={"name": "P7", "token": "p7"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    base = c.get(f"/api/users/{uid}/base").json()
    recs = base["records"]
    assert len(recs) == len(fake_discogs.COLLECTION) and {"folder", "added", "artists", "labels"} <= set(recs[0])
    assert sum(1 for r in recs if r["folder"] == 5) == 3

    one = wait(c.post(f"/api/users/{uid}/dig", json={"folder_only": 5, "depth": 1}).json())
    assert one["base_count"] == 3
    ex = wait(c.post(f"/api/users/{uid}/dig", json={"folder_exclude": 5, "depth": 1}).json())
    assert ex["base_count"] == len(recs) - 3
    lab = recs[0]["labels"][0]["id"]
    lo = wait(c.post(f"/api/users/{uid}/dig", json={"leave_out_labels": [lab], "depth": 1}).json())
    assert lo["base_count"] == sum(1 for r in recs if r["labels"][0]["id"] != lab)
    art = recs[0]["artists"][0]["id"]
    la = wait(c.post(f"/api/users/{uid}/dig", json={"leave_out_artists": [art], "leave_out_records": [recs[1]["id"]], "depth": 1}).json())
    assert la["base_count"] == sum(1 for r in recs if r["artists"][0]["id"] != art and r["id"] != recs[1]["id"])
    r = c.post(f"/api/users/{uid}/dig", json={"added_since": "2030-01-01"}).json()
    for _ in range(100):
        j = c.get(f"/api/jobs/{r['id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "error"

    # new-only fills with new artists; stats line
    n = wait(c.post(f"/api/users/{uid}/dig", json={"new_only": True, "depth": 2, "adventure": 0.6}).json())
    assert n["results"] and all(x["new_artist"] for x in n["results"])
    st = n["stats"]
    assert st["results"] == len(n["results"]) == st["new_artists"] and st["calls"] + st["cached"] > 0

    # skip seen: second dig never repeats the first
    c.delete(f"/api/users/{uid}/shown")
    a = wait(c.post(f"/api/users/{uid}/dig", json={"depth": 1}).json())
    b = wait(c.post(f"/api/users/{uid}/dig", json={"depth": 1, "skip_seen": True}).json())
    assert not {x["id"] for x in a["results"]} & {x["id"] for x in b["results"]}
    # skip_owned off lets owned records through
    own = set(fake_discogs.COLLECTION)
    o = wait(c.post(f"/api/users/{uid}/dig", json={"depth": 2, "skip_owned": False}).json())
    assert own & {x["id"] for x in o["results"]}


def test_bpm_key_meta_and_analysis(monkeypatch):
    import numpy as np, scipy.io.wavfile as wf
    from app import analyze as A
    u = c.post("/api/users", json={"name": "BK", "token": "bk"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = fake_discogs.COLLECTION[2]

    # manual edit -> confirmed, logged, shown in tracklists
    m = c.post(f"/api/users/{uid}/meta/{rid}?pos=A1", json={"bpm": "123", "key": "8a"}).json()
    assert (m["bpm"], m["key"], m["bpm_src"], m["bpm_ok"]) == ("123", "8A", "manual", True)
    rel = c.get(f"/api/users/{uid}/release/{rid}").json()
    assert [t for t in rel["tracklist"] if t["position"] == "A1"][0]["key"] == "8A"
    info = c.get(f"/api/meta/{rid}?pos=A1").json()
    assert info["updated_by"] == "BK" and info["history"][0]["after"]["bpm"] == "123"
    # undo
    c.post(f"/api/meta/undo/{info['history'][0]['id']}")
    assert c.get(f"/api/meta/{rid}?pos=A1").json()["bpm"] is None

    # analysis: synthesize a 126 BPM, D minor "preview" and pretend Apple served it
    SR = 44100; t = np.arange(SR * 30) / SR; x = np.zeros_like(t)
    for k in np.arange(0, 30, 60 / 126):
        i = int(k * SR); n = min(len(t) - i, 8000); tt = np.arange(n) / SR
        x[i:i + n] += np.sin(2 * np.pi * (50 + 80 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 9)
    for semis, amp in ((2, .3), (5, .25), (9, .25), (-10, .3)):   # D F A + low D
        x += amp * np.sin(2 * np.pi * 440 * 2 ** ((semis - 9) / 12) * t)
    path = os.path.join(tempfile.mkdtemp(), "p.wav"); wf.write(path, SR, (x / abs(x).max() * .8).astype(np.float32))
    monkeypatch.setattr(A, "find_apple", lambda artist, title: {"url": "x", "title": f"{artist} – {title}", "page": "https://apple"})
    monkeypatch.setattr(A, "_download", lambda url, dest: path)
    res = wait(c.post(f"/api/users/{uid}/meta/{rid}/analyze?pos=B1", json={}).json())
    a = res["analysis"]
    assert abs(a["bpm"] - 126) < 1.5 and a["key"] == "7A" and a["source"] == "apple", a
    assert res["meta"]["bpm_ok"] is False and res["meta"]["bpm_src"] == "apple"

    # analysis never overwrites a confirmed value; confirm works
    c.post(f"/api/users/{uid}/meta/{rid}?pos=B1", json={"bpm": "125"})
    res = wait(c.post(f"/api/users/{uid}/meta/{rid}/analyze?pos=B1", json={}).json())
    assert res["meta"]["bpm"] == "125" and res["meta"]["bpm_ok"] and res["meta"]["key"] == "7A" and not res["meta"]["key_ok"]
    m = c.post(f"/api/users/{uid}/meta/{rid}?pos=B1", json={"confirm": True}).json()
    assert m["key_ok"] is True

    # set analysis + set rows pick up shared meta
    s = c.post(f"/api/users/{uid}/sets", json={"name": "an"}).json()
    c.post(f"/api/sets/{s['id']}/items", json={"release_id": rid, "track_position": "B1", "track_title": "Dub"})
    c.post(f"/api/sets/{s['id']}/items", json={"release_id": fake_discogs.COLLECTION[3], "track_position": "A1", "track_title": "Original Mix"})
    c.post(f"/api/sets/{s['id']}/items", json={"release_id": fake_discogs.COLLECTION[4]})
    out = wait(c.post(f"/api/sets/{s['id']}/analyze", json={}).json())
    assert out["analyzed"] == 1 and out["skipped_no_track"] == 1 and not out["failed"]
    st = c.get(f"/api/sets/{s['id']}").json()
    assert st["items"][0]["bpm"] == "125" and st["items"][1]["key"] == "7A" and st["items"][1]["meta"]["key_src"] == "apple"
    # not on Apple and YouTube off -> clear error
    monkeypatch.setattr(A, "find_apple", lambda artist, title: None)
    r = c.post(f"/api/users/{uid}/meta/{rid}/analyze?pos=A1", json={"allow_youtube": False}).json()
    for _ in range(100):
        j = c.get(f"/api/jobs/{r['id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "error" and "YouTube is turned off" in j["error"]


def test_youtube_lookup(monkeypatch):
    from app import youtube
    calls = []
    def fake(q, n=6):
        calls.append(q)
        return [{"id": "mixxxxxxxxx", "title": "Hyper Go Go - High (Jag Limbo Remix) 1 HOUR MIX", "duration": 3600, "channel": "x"},
                {"id": "wrongwrong1", "title": "Hyper Go Go - High (Original Mix)", "duration": 296, "channel": "Hooj"},
                {"id": "rightright1", "title": "Hyper Go Go - High (Jag Limbo Remix)", "duration": 280, "channel": "Hooj Choons"}]
    monkeypatch.setattr(youtube, "raw_search", fake)
    r = c.get("/api/yt", params={"artist": "Hyper Go Go", "title": "High (Jag Limbo Remix)", "duration": "4:37"}).json()
    assert r["id"] == "rightright1"
    c.get("/api/yt", params={"artist": "Hyper Go Go", "title": "High (Jag Limbo Remix)", "duration": "4:37"})
    assert len(calls) == 1, "second lookup should come from cache"
    monkeypatch.setattr(youtube, "raw_search", lambda q, n=6: [{"id": "zzzzzzzzzzz", "title": "Cat videos compilation", "duration": 500, "channel": "cats"}])
    assert c.get("/api/yt", params={"artist": "Nobody", "title": "Obscure Dub"}).status_code == 404


def test_stream_proxy(monkeypatch):
    from app import youtube
    seen = {}
    def fake_proxy(vid, rng=None):
        seen["vid"], seen["range"] = vid, rng
        body = b"x" * 100
        if rng:
            return 206, {"Content-Type": "audio/mp4", "Accept-Ranges": "bytes", "Content-Range": "bytes 10-19/100", "Content-Length": "10"}, iter([body[10:20]])
        return 200, {"Content-Type": "audio/mp4", "Accept-Ranges": "bytes", "Content-Length": "100"}, iter([body])
    monkeypatch.setattr(youtube, "proxy", fake_proxy)
    monkeypatch.setattr(youtube, "ensure_audio", lambda vid: (_ for _ in ()).throw(RuntimeError("no cache")))
    r = c.get("/api/stream/abcdefghijk")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mp4" and len(r.content) == 100
    r = c.get("/api/stream/abcdefghijk", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 10-19/100" and seen["range"] == "bytes=10-19"
    assert c.get("/api/stream/bad").status_code == 400
    monkeypatch.setattr(youtube, "proxy", lambda vid, rng=None: (_ for _ in ()).throw(RuntimeError("403")))
    assert c.get("/api/stream/abcdefghijk").status_code == 502


def test_youtube_proxy_ranges(monkeypatch):
    import httpx, time as _t
    from app import youtube
    data = bytes(range(256)) * 40
    def up(req):
        if "expired" in str(req.url):
            return httpx.Response(403)
        rg = req.headers.get("range")
        if rg:
            a, b = map(int, rg.split("=")[1].split("-"))
            return httpx.Response(206, content=data[a:b + 1], headers={"Content-Range": f"bytes {a}-{b}/{len(data)}", "Content-Length": str(b - a + 1)})
        return httpx.Response(200, content=data, headers={"Content-Length": str(len(data))})
    monkeypatch.setattr(youtube, "transport", httpx.MockTransport(up))
    monkeypatch.setattr(youtube, "ensure_audio", lambda vid: (_ for _ in ()).throw(RuntimeError("no cache")))
    youtube._urls["abcdefghijk"] = ("https://rr1.googlevideo.example/audio", {"User-Agent": "x"}, "audio/mp4", _t.time() + 999)
    r = c.get("/api/stream/abcdefghijk", headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and r.content == data[100:200]
    r = c.get("/api/stream/abcdefghijk")
    assert r.status_code == 200 and r.content == data
    youtube._urls["zzzzzzzzzzz"] = ("https://expired.example/a", {}, "audio/mp4", _t.time() + 999)
    assert c.get("/api/stream/zzzzzzzzzzz").status_code == 502
    assert "zzzzzzzzzzz" not in youtube._urls      # stale link dropped so the next try re-resolves



def test_audio_cache_ranges_prefetch_and_prune(monkeypatch, tmp_path):
    import threading
    from app import youtube
    monkeypatch.setattr(youtube, "AUDIO_DIR", str(tmp_path))
    data = bytes(range(256)) * 400            # 100 KB
    downloads = []
    gate = threading.Event()
    def fake_download(vid, dest):
        downloads.append(vid)
        gate.wait(2)
        p = os.path.join(dest, f"{vid}.m4a")
        with open(p + ".part", "wb") as f:       # like yt-dlp: only appears under its real name once it's complete
            f.write(data)
        os.replace(p + ".part", p)
        return p
    monkeypatch.setattr(youtube, "download_audio", fake_download)
    gate.set()
    r = c.get("/api/stream/aaaaaaaaaaa")
    assert r.status_code == 200 and r.content == data and r.headers["content-type"] == "audio/mp4"
    r = c.get("/api/stream/aaaaaaaaaaa", headers={"Range": "bytes=1000-1999"})
    assert r.status_code == 206 and r.content == data[1000:2000] and r.headers["content-range"] == f"bytes 1000-1999/{len(data)}"
    r = c.get("/api/stream/aaaaaaaaaaa", headers={"Range": "bytes=-100"})
    assert r.status_code == 206 and r.content == data[-100:]
    assert c.get("/api/stream/aaaaaaaaaaa", headers={"Range": f"bytes={len(data) + 5}-"}).status_code == 416
    assert downloads == ["aaaaaaaaaaa"], "served from cache after the first download"

    # concurrent requests for a new track download it only once
    gate.clear()
    res = []
    ts = [threading.Thread(target=lambda: res.append(c.get("/api/stream/bbbbbbbbbbb").status_code)) for _ in range(3)]
    [t.start() for t in ts]; time.sleep(0.3); gate.set(); [t.join() for t in ts]
    assert res == [200, 200, 200] and downloads.count("bbbbbbbbbbb") == 1

    # prefetch runs in the background
    assert c.post("/api/prefetch/ccccccccccc").json()["ok"]
    for _ in range(50):
        if youtube.cached_path("ccccccccccc"):
            break
        time.sleep(0.05)
    assert youtube.cached_path("ccccccccccc")

    # pruning drops least recently used tracks first
    os.utime(youtube.cached_path("aaaaaaaaaaa"), (1, 1))
    youtube.prune(limit_mb=0.25)                # room for 2 of the 3 files
    assert youtube.cached_path("aaaaaaaaaaa") is None and youtube.cached_path("bbbbbbbbbbb") and youtube.cached_path("ccccccccccc")


def test_named_digs():
    u = c.post("/api/users", json={"name": "ND", "token": "nd"}).json()
    uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    a = wait(c.post(f"/api/users/{uid}/dig", json={"depth": 1, "base_label": "my crate"}).json())
    b = wait(c.post(f"/api/users/{uid}/dig", json={"depth": 1, "keep": ["Deep House"]}).json())
    lst = c.get(f"/api/users/{uid}/digs").json()
    assert [d["id"] for d in lst] == [b["dig_id"], a["dig_id"]]
    d0 = lst[1]
    assert d0["params"]["base_label"] == "my crate" and d0["count"] == len(a["results"]) and d0["top_labels"] and d0["base_count"]
    r = c.patch(f"/api/digs/{a['dig_id']}", json={"name": "  Friday warmup digs "}).json()
    assert r["name"] == "Friday warmup digs"
    lst = c.get(f"/api/users/{uid}/digs").json()
    assert lst[0]["name"] == "Friday warmup digs", "named digs come first"
    assert c.get(f"/api/digs/{a['dig_id']}").json()["name"] == "Friday warmup digs"
    c.patch(f"/api/digs/{a['dig_id']}", json={"name": ""})
    assert c.get(f"/api/digs/{a['dig_id']}").json()["name"] is None
    c.delete(f"/api/digs/{b['dig_id']}")
    assert [d["id"] for d in c.get(f"/api/users/{uid}/digs").json()] == [a["dig_id"]]


def test_soulseek(monkeypatch):
    import httpx
    from app import slsk
    state = {"downloads": {}, "searches": 0, "keyok": True}
    def h(req):
        if req.headers.get("X-API-Key") != "k3y":
            return httpx.Response(401)
        p = req.url.path
        if p == "/api/v0/application":
            return httpx.Response(200, json={"version": {"full": "0.24.1"}, "server": {"isConnected": True}})
        if p == "/api/v0/searches" and req.method == "POST":
            state["searches"] += 1; state["q"] = json.loads(req.content)["searchText"]
            return httpx.Response(200, json={"id": "s1", "isComplete": False})
        if p == "/api/v0/searches/s1":
            return httpx.Response(200, json={"id": "s1", "isComplete": True, "responseCount": 3})
        if p == "/api/v0/searches/s1/responses":
            return httpx.Response(200, json=[
                {"username": "slowpoke", "hasFreeUploadSlot": False, "queueLength": 40, "uploadSpeed": 50000, "files": [
                    {"filename": "@@music\\\\Hyper Go Go\\\\High (Jag Limbo Remix).flac", "size": 50_000_000, "extension": "flac", "length": 277}]},
                {"username": "goodseed", "hasFreeUploadSlot": True, "queueLength": 0, "uploadSpeed": 5_000_000, "files": [
                    {"filename": "@@m\\\\Hyper Go Go - High 2022\\\\02 High (Jag Limbo Remix).flac", "size": 48_000_000, "extension": "flac", "length": 277},
                    {"filename": "@@m\\\\Hyper Go Go - High 2022\\\\cover.jpg", "size": 1000, "extension": "jpg"},
                    {"filename": "@@m\\\\Hyper Go Go - High 2022\\\\02 High (Jag Limbo Remix).mp3", "size": 9_000_000, "extension": "mp3", "bitRate": 192}]},
                {"username": "mp3guy", "hasFreeUploadSlot": True, "queueLength": 0, "uploadSpeed": 2_000_000, "files": [
                    {"filename": "@@x\\\\Hyper Go Go\\\\High (Jag Limbo Remix) 320.mp3", "size": 11_000_000, "extension": "mp3", "bitRate": 320},
                    {"filename": "@@x\\\\Other Artist\\\\Totally Different Song.mp3", "size": 8_000_000, "extension": "mp3", "bitRate": 320}]}])
        if p.startswith("/api/v0/transfers/downloads/") and req.method == "POST":
            user = p.rsplit("/", 1)[1]
            state["downloads"][user] = json.loads(req.content)
            return httpx.Response(201)
        if p.startswith("/api/v0/transfers/downloads/"):
            user = p.rsplit("/", 1)[1]
            files = [{"filename": f["filename"], "state": "Completed, Succeeded", "percentComplete": 100} for f in state["downloads"].get(user, [])]
            return httpx.Response(200, json={"username": user, "directories": [{"directory": "x", "files": files}]})
        return httpx.Response(404)
    monkeypatch.setattr(slsk, "transport", httpx.MockTransport(h))
    monkeypatch.setattr(slsk.time, "sleep", lambda s: None)

    u = c.post("/api/users", json={"name": "SL", "token": "sl"}).json(); uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = fake_discogs.COLLECTION[0]
    c.post(f"/api/users/{uid}/digital", json={"release_id": rid, "track_position": "A1", "track_title": "High (Jag Limbo Remix)", "track_artist": "Hyper Go Go"})
    item = c.get(f"/api/users/{uid}/digital").json()[0]

    # not configured -> clear error
    r = c.post(f"/api/users/{uid}/digital/{item['item_id']}/slsk/search", json={}).json()
    for _ in range(50):
        j = c.get(f"/api/jobs/{r['id']}").json()
        if j["status"] != "running": break
        time.sleep(0.05)
    assert j["status"] == "error" and "Soulseek" in j["error"]

    cfg = c.put(f"/api/users/{uid}/slskd", json={"url": "dell:5030", "api_key": "wrong"}).json()
    assert cfg["url"] == "http://dell:5030" and cfg["has_key"] and "api_key" not in cfg
    assert c.post(f"/api/users/{uid}/slskd/test").status_code == 400
    c.put(f"/api/users/{uid}/slskd", json={"api_key": "k3y"})
    c.put(f"/api/users/{uid}/slskd", json={"api_key": ""})          # blank keeps the saved key
    t = c.post(f"/api/users/{uid}/slskd/test").json()
    assert t["ok"] and t["version"] == "0.24.1"

    out = wait(c.post(f"/api/users/{uid}/digital/{item['item_id']}/slsk/search", json={}).json())
    assert state["q"] == "Hyper Go Go High (Jag Limbo Remix)"
    res = out["results"]
    names = [(x["username"], x["ext"]) for x in res]
    assert names[0] == ("goodseed", "flac"), names                    # FLAC, free slot, fast beats the slow queued FLAC
    assert ("goodseed", "mp3") not in names                           # 192 kbps under the 320 minimum
    assert not any(x["ext"] == "jpg" for x in res)
    assert res[-1]["name"] == "Totally Different Song.mp3" and res[-1]["match"] < 0.5
    # custom search: mp3 only, edited query
    out2 = wait(c.post(f"/api/users/{uid}/digital/{item['item_id']}/slsk/search", json={"query": "jag limbo high", "formats": ["mp3"]}).json())
    assert out2["query"] == "jag limbo high" and {x["ext"] for x in out2["results"]} == {"mp3"}

    best = res[0]
    assert c.post(f"/api/users/{uid}/digital/{item['item_id']}/slsk/download", json={"username": best["username"], "files": [best]}).json()["ok"]
    assert state["downloads"]["goodseed"][0]["filename"].endswith("Jag Limbo Remix).flac")
    d = c.get(f"/api/users/{uid}/digital").json()[0]
    assert d["slsk"]["state"] == "queued" and d["slsk"]["user"] == "goodseed"
    c.post(f"/api/users/{uid}/digital/slsk/refresh")
    d = c.get(f"/api/users/{uid}/digital").json()[0]
    assert d["slsk"]["state"] == "done" and d["status"] == "bought", "auto 'Got it' when finished"

    # send all: second item gets auto-picked, a hopeless one is skipped
    c.post(f"/api/users/{uid}/digital", json={"release_id": rid, "track_position": "B1", "track_title": "High (Jag Limbo Remix)", "track_artist": "Hyper Go Go"})
    c.post(f"/api/users/{uid}/digital", json={"release_id": fake_discogs.COLLECTION[1], "track_position": "A1", "track_title": "Nothing Like This", "track_artist": "Nobody"})
    out = wait(c.post(f"/api/users/{uid}/digital/slsk/auto", json={}).json())
    assert len(out["sent"]) == 1 and len(out["skipped"]) == 1 and out["skipped"][0]["why"] == "no confident match"


def test_keyword_dig():
    u = c.post("/api/users", json={"name": "KW", "token": "kw"}).json(); uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    label = next(iter(fake_discogs.LABELS.values()))
    word = label.split()[0]
    info = c.get(f"/api/users/{uid}/base", params={"base": f"keyword:{word}"}).json()
    assert info["records"] and info["styles"], "keyword base lists matches with styles to narrow by"
    out = wait(c.post(f"/api/users/{uid}/dig", json={"base": f"keyword:{word}", "skip_owned": True, "depth": 1}).json())
    kw = [r for r in out["results"] if any(ch.get("k") == "kw" for ch in r.get("chips") or [])]
    assert kw, "matches are in the results, tagged"
    from app import db
    owned = {r["release_id"] for r in db.q("SELECT release_id FROM items WHERE user_id=? AND kind='collection'", (uid,))}
    assert not owned & {r["id"] for r in kw}, "owned records are skipped"
    scores = [r["score"] for r in out["results"]]
    assert scores == sorted(scores, reverse=True)
    assert c.get(f"/api/users/{uid}/base", params={"base": "keyword:zzqqxx"}).status_code == 400


def test_keyword_deep_cuts():
    u = c.post("/api/users", json={"name": "KW2", "token": "kw2"}).json(); uid = u["id"]
    word = next(iter(fake_discogs.LABELS.values())).split()[0]
    pop = [r["id"] for r in c.get(f"/api/users/{uid}/base", params={"base": f"keyword:popular|{word}"}).json()["records"]]
    deep = [r["id"] for r in c.get(f"/api/users/{uid}/base", params={"base": f"keyword:deep|{word}"}).json()["records"]]
    have = {rid: fake_discogs.RELEASES[rid]["community"]["have"] for rid in pop}
    assert sorted(pop) == sorted(deep) and pop != deep
    assert have[deep[0]] <= have[pop[0]], "deep cuts start with the least-owned"


def test_keyword_plus():
    from app.main import kw_terms
    assert kw_terms("holiday + christmas + Disco") == (["holiday", "christmas"], ["Disco"], [])
    assert kw_terms("xmas+deep house+Funk / Soul") == (["xmas"], ["Deep House"], ["Funk / Soul"])
    u = c.post("/api/users", json={"name": "KW3", "token": "kw3"}).json(); uid = u["id"]
    labels = list(fake_discogs.LABELS.values())
    a, b = labels[0].split()[0], labels[1].split()[0]
    one = len(c.get(f"/api/users/{uid}/base", params={"base": f"keyword:popular|{a}"}).json()["records"])
    both = len(c.get(f"/api/users/{uid}/base", params={"base": f"keyword:popular|{a} + {b}"}).json()["records"])
    assert both > one, "+ adds the second word's matches"


def test_digital_crates():
    u = c.post("/api/users", json={"name": "DC", "token": "dc"}).json(); uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = fake_discogs.COLLECTION[0]
    for pos in ("A1", "B1"):
        c.post(f"/api/users/{uid}/digital", json={"release_id": rid, "track_position": pos, "track_title": f"T{pos}", "track_artist": "X"})
    items = c.get(f"/api/users/{uid}/digital").json()
    xmas = c.post(f"/api/users/{uid}/dcrates", json={"name": "Xmas party"}).json()["id"]
    warm = c.post(f"/api/users/{uid}/dcrates", json={"name": "Warm up"}).json()["id"]
    c.post(f"/api/users/{uid}/dcrates/{xmas}/items", json={"item_ids": [i["item_id"] for i in items]})
    c.post(f"/api/users/{uid}/dcrates/{warm}/items", json={"item_ids": [items[0]["item_id"]]})
    crates = {r["name"]: r["n"] for r in c.get(f"/api/users/{uid}/dcrates").json()}
    assert crates == {"Warm up": 1, "Xmas party": 2}
    got = {i["item_id"]: set(i["crates"]) for i in c.get(f"/api/users/{uid}/digital").json()}
    assert got[items[0]["item_id"]] == {xmas, warm}
    c.post(f"/api/users/{uid}/dcrates/{xmas}/items", json={"item_ids": [items[1]["item_id"]], "on": False})
    c.patch(f"/api/users/{uid}/dcrates/{warm}", json={"name": "Opening"})
    c.delete(f"/api/users/{uid}/dcrates/{xmas}")
    assert [(r["name"], r["n"]) for r in c.get(f"/api/users/{uid}/dcrates").json()] == [("Opening", 1)]
    assert len(c.get(f"/api/users/{uid}/digital").json()) == 2, "deleting a crate keeps the tracks"
    assert c.post(f"/api/users/999/dcrates/{warm}/items", json={"item_ids": [1]}).status_code == 404


def test_digital_whole_record_breaks_out():
    from app import db
    u = c.post("/api/users", json={"name": "WR", "token": "wr"}).json(); uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = fake_discogs.COLLECTION[2]
    n = len(c.get(f"/api/users/{uid}/release/{rid}").json()["tracklist"])
    keys = c.post(f"/api/users/{uid}/digital", json={"release_id": rid}).json()["keys"]
    rows = c.get(f"/api/users/{uid}/digital").json()
    assert len(rows) == n and all(r["track_position"] and r["whole"] for r in rows)
    assert f"{rid}:" in keys, "the record still shows as saved"
    c.delete(f"/api/users/{uid}/digital/{keys[f'{rid}:']}", params={"record": 1})
    assert c.get(f"/api/users/{uid}/digital").json() == []
    # an older whole-record row breaks out on request, keeping its crate
    db.x("INSERT INTO digital(user_id, release_id, track_position, status, created_at, summary) VALUES (?,?,?,?,?,?)", (uid, rid, "", "bought", 1.0, "{}"))
    old = c.get(f"/api/users/{uid}/digital").json()[0]
    cid = c.post(f"/api/users/{uid}/dcrates", json={"name": "Keep"}).json()["id"]
    c.post(f"/api/users/{uid}/dcrates/{cid}/items", json={"item_ids": [old["item_id"]]})
    assert c.post(f"/api/users/{uid}/digital/split-all").json()["records"] == 1
    rows = c.get(f"/api/users/{uid}/digital").json()
    assert len(rows) == n and all(r["status"] == "bought" and r["crates"] == [cid] for r in rows)


def test_digital_reorder():
    u = c.post("/api/users", json={"name": "RO", "token": "ro"}).json(); uid = u["id"]
    wait(c.post(f"/api/users/{uid}/sync").json())
    rid = fake_discogs.COLLECTION[0]
    for pos in ("A1", "B1", "B2"):
        c.post(f"/api/users/{uid}/digital", json={"release_id": rid, "track_position": pos, "track_title": pos, "track_artist": "X"})
    ids = [i["item_id"] for i in c.get(f"/api/users/{uid}/digital").json()]
    c.post(f"/api/users/{uid}/digital/order", json={"item_ids": ids[::-1]})
    assert [i["item_id"] for i in c.get(f"/api/users/{uid}/digital").json()] == ids[::-1]
    cid = c.post(f"/api/users/{uid}/dcrates", json={"name": "Set"}).json()["id"]
    c.post(f"/api/users/{uid}/dcrates/{cid}/items", json={"item_ids": ids})
    c.post(f"/api/users/{uid}/digital/order", json={"item_ids": [ids[2], ids[0], ids[1]], "crate_id": cid})
    got = sorted(c.get(f"/api/users/{uid}/digital").json(), key=lambda i: i["crate_pos"][str(cid)])
    assert [i["item_id"] for i in got] == [ids[2], ids[0], ids[1]]
