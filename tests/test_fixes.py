"""Regressions found in the December 2026 review."""
import httpx
import pytest

from test_e2e import c, wait  # noqa: sets up the temp database first
from app import db, discogs, main, slsk


@pytest.fixture
def uid():
    u = db.x("INSERT INTO users(name, username, token) VALUES('Fix', 'fix', 'x')")
    yield u
    c.delete(f"/api/users/{u}")


def crate(uid, *rows):
    for i, (user, state) in enumerate(rows):
        db.x("INSERT INTO digital(user_id, release_id, track_position, track_title, track_artist, status, slsk_user, slsk_file, slsk_state, summary) "
             "VALUES(?,?,?,?,?,?,?,?,?,?)", (uid, i + 1, "A", f"Song{i}", "Artist", "want", user, "old.flac" if user else None, state, "{}"))


def fake_slskd(monkeypatch, handler):
    seen = []

    def h(req):
        seen.append((req.method, req.url.raw_path.decode()))
        return handler(req)
    monkeypatch.setattr(slsk, "transport", httpx.MockTransport(h))
    monkeypatch.setattr(slsk.time, "sleep", lambda s: None)
    return seen


def test_one_cleared_download_does_not_block_the_rest(uid, monkeypatch):
    fake_slskd(monkeypatch, lambda r: httpx.Response(404) if "cleared" in str(r.url) else httpx.Response(
        200, json={"directories": [{"files": [{"filename": "old.flac", "state": "Completed, Succeeded"}]}]}))
    slsk.set_cfg(uid, url="http://x:5030", api_key="k")
    crate(uid, ("cleared", "queued"), ("ok", "queued"))
    c.post(f"/api/users/{uid}/digital/slsk/refresh")
    assert [r["slsk_state"] for r in db.q("SELECT slsk_state FROM digital WHERE user_id=? ORDER BY id", (uid,))] == ["gone", "done"]


def test_send_all_survives_a_refusal_and_retries_failed_ones(uid, monkeypatch):
    def h(r):
        p = r.url.path
        if r.method == "POST" and p.endswith("/searches"):
            return httpx.Response(200, json={"id": "s"})
        if p.endswith("/responses"):
            return httpx.Response(200, json=[{"username": u, "hasFreeUploadSlot": True, "files": [{"filename": f, "size": 1}]}
                                             for u, f in (("bad", "Artist Song0.flac"), ("good", "Artist Song1.flac"))])
        if "transfers" in p:
            return httpx.Response(500 if "bad" in p else 201)
        return httpx.Response(200, json={"isComplete": True})
    fake_slskd(monkeypatch, h)
    slsk.set_cfg(uid, url="http://x:5030", api_key="k")
    crate(uid, (None, None), ("someone", "failed"))
    out = wait(c.post(f"/api/users/{uid}/digital/slsk/auto", json={}).json())
    assert len(out["sent"]) == 1 and len(out["skipped"]) == 1 and out["sent"][0]["user"] == "good"


def test_long_search_is_stopped_so_results_arrive(uid, monkeypatch):
    stopped = []

    def h(r):
        if r.method == "PUT":
            stopped.append(1)
        if r.url.path.endswith("/responses"):
            return httpx.Response(200, json=[{"username": "u", "files": [{"filename": "a.flac"}]}] if stopped else [])
        return httpx.Response(200, json={"id": "s", "isComplete": bool(stopped)})
    seen = fake_slskd(monkeypatch, h)
    assert slsk.search({**slsk.DEFAULTS, "url": "http://x:5030"}, "q", timeout_s=-6.0)
    assert seen[-1][0] == "DELETE"


def test_odd_usernames(monkeypatch):
    seen = fake_slskd(monkeypatch, lambda r: httpx.Response(201))
    slsk.enqueue({"url": "http://x:5030"}, "dj/who?#1", [{"filename": "f", "size": 1}])
    assert seen[0][1].endswith("/dj%2Fwho%3F%231")


def test_discogs_errors_are_readable_and_retried(uid, monkeypatch):
    monkeypatch.setattr(discogs, "RETRY_WAIT", 0)
    monkeypatch.setattr(discogs, "transport", httpx.MockTransport(lambda r: httpx.Response(401)))
    r = c.get(f"/api/users/{uid}/search?q=zzz-not-cached")
    assert r.status_code == 502 and "token" in r.json()["detail"]
    n = []

    def flaky(r):
        n.append(1)
        if len(n) == 1:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(503 if len(n) == 2 else 200, json={"id": 987654})
    monkeypatch.setattr(discogs, "transport", httpx.MockTransport(flaky))
    assert discogs.Discogs("t").release(987654)["id"] == 987654


def test_removing_a_person_removes_everything(uid):
    slsk.set_cfg(uid, url="http://x", api_key="secret")
    c.post(f"/api/users/{uid}/dcrates", json={"name": "Xmas"})
    c.delete(f"/api/users/{uid}")
    for t in ("user_prefs", "dcrates"):
        assert not db.q(f"SELECT 1 FROM {t} WHERE user_id=?", (uid,))


def test_set_export_name_and_readding(uid):
    sid = c.post(f"/api/users/{uid}/sets", json={"name": "Xmas 🎄"}).json()["id"]
    r = c.get(f"/api/sets/{sid}/export.csv")
    assert r.status_code == 200 and "Xmas%20" in r.headers["content-disposition"]
    add = lambda **k: c.post(f"/api/sets/{sid}/items", json={"release_id": 5, **k}).json()["items"][0]  # noqa
    add(track_position="A1", track_title="One")
    db.x("UPDATE set_items SET bpm='120' WHERE set_id=?", (sid,))
    assert add()["track_position"] == "A1", "adding again without a track keeps the chosen one"
    assert not add(track_position="B1", track_title="Two")["bpm"], "a new track doesn't inherit the old BPM"


def test_keyword_styles():
    assert main.kw_terms("disco + funk") == ([""], ["Disco", "Funk"], [])
    assert main.kw_terms("xmas + italo disco") == (["xmas"], ["Italo-Disco"], [])
    assert main.kw_terms("santa + children’s") == (["santa"], [], ["Children's"])


def test_failed_swap_keeps_old_rows(uid):
    db.x("INSERT INTO items VALUES (?,1,'collection',0,'')", (uid,))
    with pytest.raises(Exception):
        db.replace_rows("DELETE FROM items WHERE user_id=?", (uid,), "INSERT INTO items VALUES (?,?,?,?,?)", [(1, 2)])
    assert len(db.q("SELECT 1 FROM items WHERE user_id=?", (uid,))) == 1


def test_missing_dig():
    assert c.patch("/api/digs/999999", json={"name": "x"}).status_code == 404


def test_add_to_collection_once_and_undo(uid):
    import fake_discogs
    fake_discogs.ADDED.clear()
    rid = 1003
    r = c.post(f"/api/users/{uid}/collection/{rid}").json()
    assert r == {"ok": True, "already": False, "instance_id": 777}
    assert c.post(f"/api/users/{uid}/collection/{rid}").json()["already"]
    assert fake_discogs.ADDED == [("POST", rid, None)], "a second press must not add a second copy"
    assert any(t["release_id"] == rid for t in c.get(f"/api/users/{uid}/tracks").json()["tracks"])
    c.delete(f"/api/users/{uid}/collection/{rid}?instance=777")
    assert fake_discogs.ADDED[-1] == ("DELETE", rid, "777")
    assert c.get(f"/api/users/{uid}/library").json() == []
    assert c.post(f"/api/users/{uid}/collection/99999999").status_code == 404


def test_add_to_collection_never_retries(uid, monkeypatch):
    n = []

    def h(req):
        if req.method == "POST":
            n.append(1)
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"id": 1005, "title": "T"})
    monkeypatch.setattr(discogs, "transport", httpx.MockTransport(h))
    r = c.post(f"/api/users/{uid}/collection/1005")
    assert r.status_code == 502 and "may or may not" in r.json()["detail"] and len(n) == 1
    assert c.get(f"/api/users/{uid}/library").json() == []


def test_heard_records_can_be_removed_from_found(uid):
    c.post(f"/api/users/{uid}/found/1004", json={"status": "heard"})
    c.post(f"/api/users/{uid}/found/1006", json={"status": "wanted"})
    assert {f["id"]: f["status"] for f in c.get(f"/api/users/{uid}/found").json()} == {1004: "heard", 1006: "wanted"}
    for rid in (1004, 1006):
        c.delete(f"/api/users/{uid}/found/{rid}")
    assert [f["id"] for f in c.get(f"/api/users/{uid}/found").json()] == [1006]
