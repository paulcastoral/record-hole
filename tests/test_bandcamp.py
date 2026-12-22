"""Bandcamp tab against a fake Bandcamp. Run: python -m pytest -q tests"""
import os
import sys
import tempfile

os.environ.setdefault("RECORDHOLE_DB", os.path.join(tempfile.mkdtemp(), "t.db"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import fake_bandcamp  # noqa
from app import bandcamp, db  # noqa
bandcamp.transport = fake_bandcamp.transport
bandcamp.MIN_GAP = 0

from fastapi.testclient import TestClient  # noqa
from app.main import app  # noqa

c = TestClient(app)
ALBUM = "https://harbourrecords.bandcamp.com/album/low-tide-ep"


def test_parse_album_page():
    rec, files = bandcamp.parse_release(fake_bandcamp.page(fake_bandcamp.TRALBUM, fake_bandcamp.LD), ALBUM + "/")
    assert rec["title"] == "Low Tide EP" and rec["artist"] == "Night Dub Unit"
    assert rec["label"] == "Harbour Records" and rec["catno"] == "HBR012" and rec["year"] == 2025
    assert rec["uri"] == ALBUM and rec["id"].startswith("bc")
    assert [t["position"] for t in rec["tracklist"]] == ["1", "2", "3"]
    assert rec["tracklist"][0]["duration"] == "6:52"
    assert rec["tracklist"][1]["artist"] == ""                      # same as the release artist
    assert rec["tracklist"][2]["artist"] == "Guest Feature" and not rec["tracklist"][2]["streamable"]
    assert set(files) == {"1", "2"}
    assert "dub techno" in rec["tags"]


def test_label_falls_back_to_publisher_and_self_release_has_none():
    ld = dict(fake_bandcamp.LD, albumRelease=[{"name": "x"}])
    rec, _ = bandcamp.parse_release(fake_bandcamp.page(fake_bandcamp.TRALBUM, ld), ALBUM)
    assert rec["label"] == "Harbour Records" and rec["catno"] == ""
    ld = dict(ld, publisher={"name": "Night Dub Unit"})
    rec, _ = bandcamp.parse_release(fake_bandcamp.page(fake_bandcamp.TRALBUM, ld), ALBUM)
    assert rec["label"] == ""


def test_search_kinds_and_custom_domains():
    albums = c.get("/api/bc/search", params={"q": "low tide"}).json()
    assert [a["title"] for a in albums] == ["Low Tide EP"] and albums[0]["kind"] == "album"
    labels = c.get("/api/bc/search", params={"q": "harbour", "kind": "label"}).json()
    assert [x["name"] for x in labels] == ["Harbour Records"]
    artists = c.get("/api/bc/search", params={"q": "night", "kind": "artist"}).json()
    assert [x["name"] for x in artists] == ["Night Dub Unit"]
    assert bandcamp.allowed("https://nightdub.example/album/x")       # seen in search results
    tracks = c.get("/api/bc/search", params={"q": "one off", "kind": "track"}).json()
    assert tracks[0]["image"].endswith("a99_9.jpg")


def test_release_and_stream():
    rec = c.get("/api/bc/release", params={"url": ALBUM}).json()
    assert rec["catno"] == "HBR012" and "file" not in str(rec)
    r = c.get("/api/bc/stream", params={"url": ALBUM, "pos": "2"}, follow_redirects=False)
    assert r.status_code == 302 and "tok2" in r.headers["location"]
    assert c.get("/api/bc/stream", params={"url": ALBUM, "pos": "3"}).status_code == 404   # not streamable


def test_track_page():
    rec = c.get("/api/bc/release", params={"url": "https://soloact.bandcamp.com/track/one-off"}).json()
    assert rec["kind"] == "track" and rec["tracklist"][0]["position"] == "1" and rec["label"] == ""
    r = c.get("/api/bc/stream", params={"url": "https://soloact.bandcamp.com/track/one-off", "pos": "1"}, follow_redirects=False)
    assert r.headers["location"].startswith("https://t4.bcbits.com/")


def test_only_bandcamp_pages_are_fetched():
    before = len(fake_bandcamp.calls)
    for bad in ("http://harbourrecords.bandcamp.com/album/x", "https://evil.example/album/x",
                "https://bandcamp.com.evil.example/x", "file:///etc/passwd", "https://169.254.169.254/latest"):
        assert c.get("/api/bc/release", params={"url": bad}).status_code == 400
        assert c.get("/api/bc/stream", params={"url": bad, "pos": "1"}).status_code == 400
    assert len(fake_bandcamp.calls) == before


def test_cached_release_skips_bandcamp():
    c.get("/api/bc/release", params={"url": ALBUM})
    before = len(fake_bandcamp.calls)
    c.get("/api/bc/release", params={"url": ALBUM})
    c.get("/api/bc/stream", params={"url": ALBUM, "pos": "1"}, follow_redirects=False)
    assert len(fake_bandcamp.calls) == before


# ---------------------------------------------------------------- BPM catalog
import time  # noqa
from app import analyze  # noqa

READINGS = {"tok1": 124.0, "tok2": 62.5, "tok3": 127.0}


def fake_analyze_url(url, progress=lambda m: None):
    bpm = next(v for k, v in READINGS.items() if k in url)
    return {"bpm": bpm, "alt_bpm": bpm * 2 if bpm < 88 else None, "key": "8A", "key_name": "A minor"}


analyze.analyze_url = fake_analyze_url
SOLO = "https://soloact.bandcamp.com/track/one-off"


def job(r):
    j = r.json()
    for _ in range(100):
        s = c.get(f"/api/jobs/{j['id']}").json()
        if s["status"] != "running":
            return s
        time.sleep(0.02)


def test_analyze_saves_and_shows_on_release():
    s = job(c.post("/api/bc/analyze", json={"url": ALBUM, "pos": "1"}))
    assert s["status"] == "done" and s["result"]["bpm"] == "124" and s["result"]["bpm_ok"] is False
    rec = c.get("/api/bc/release", params={"url": ALBUM}).json()
    assert rec["tracklist"][0]["bpm"] == "124" and rec["tracklist"][0]["key"] == "8A"
    assert rec["tracklist"][1]["bpm"] is None
    row = db.q1("SELECT * FROM bc_tracks WHERE url=? AND position='1'", (ALBUM,))
    assert row["title"] == "Low Tide" and row["label"] == "Harbour Records" and row["catno"] == "HBR012"


def test_unstreamable_track_fails_cleanly():
    s = job(c.post("/api/bc/analyze", json={"url": ALBUM, "pos": "3"}))
    assert s["status"] == "error" and "can't be streamed" in s["error"]


def test_similar_counts_half_time_and_skips_far_tracks():
    job(c.post("/api/bc/analyze", json={"url": ALBUM, "pos": "1"}))      # 124
    job(c.post("/api/bc/analyze", json={"url": ALBUM, "pos": "2"}))      # 62.5 -> 125 double time
    job(c.post("/api/bc/analyze", json={"url": SOLO, "pos": "1"}))       # 127
    near = c.get("/api/bc/similar", params={"bpm": 124.5, "tol": 0.02}).json()
    assert [(x["title"], x["time"]) for x in near] == [("Low Tide", ""), ("Harbour Lights (Dub)", "double time")]
    assert near[0]["pitch"] == 0.4 and near[1]["pitch"] == -0.4
    wide = c.get("/api/bc/similar", params={"bpm": 124, "tol": 0.04, "url": ALBUM, "pos": "1"}).json()
    assert [x["title"] for x in wide] == ["Harbour Lights (Dub)", "One Off"]       # playing track left out
    assert c.get("/api/bc/stats").json()["tracks"] == 3


def test_manual_bpm_is_kept_over_reanalysis():
    assert c.post("/api/bc/meta", json={"url": SOLO, "pos": "1", "bpm": "126"}).json()["bpm_ok"] is True
    s = job(c.post("/api/bc/analyze", json={"url": SOLO, "pos": "1"}))
    assert s["result"]["bpm"] == "126"
    s = job(c.post("/api/bc/analyze", json={"url": SOLO, "pos": "1", "overwrite": True}))
    assert s["result"]["bpm"] == "127" and s["result"]["bpm_ok"] is False


def test_bot_check_page_is_reported_and_not_cached(monkeypatch):
    import httpx
    page = "<html><head><title>Client Challenge</title></head></html>"
    monkeypatch.setattr(bandcamp, "transport", httpx.MockTransport(lambda r: httpx.Response(200, text=page)))
    r = c.get("/api/bc/search", params={"q": "blocked one"})
    assert r.status_code == 502 and "bot check" in r.json()["detail"]
    r = c.get("/api/bc/release", params={"url": "https://blocked.bandcamp.com/album/x"})
    assert r.status_code == 502 and "bot check" in r.json()["detail"]
    monkeypatch.setattr(bandcamp, "transport", fake_bandcamp.transport)
    assert c.get("/api/bc/search", params={"q": "blocked one"}).status_code == 200
