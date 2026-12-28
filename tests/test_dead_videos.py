import httpx
import pytest

from test_e2e import c  # noqa: F401 (sets up the temp database first)
from app import db, main, youtube

FOUND = [{"id": "goodone0001", "title": "Artist - Song", "duration": 400, "channel": "A"}, {"id": "goodone0002", "title": "Artist Song (vinyl)", "duration": 402, "channel": "B"},
         {"id": "wrong000001", "title": "Something else", "duration": 400, "channel": "C"}]


@pytest.fixture
def yt(monkeypatch, tmp_path):
    db.x("DELETE FROM cache WHERE key LIKE 'yt%'")
    monkeypatch.setattr(youtube, "raw_search", lambda q, n=6: FOUND)
    monkeypatch.setattr(youtube, "AUDIO_DIR", str(tmp_path))
    calls = []

    def fail(why):
        def dl(vid, dest):
            calls.append(vid)
            raise RuntimeError(why)
        monkeypatch.setattr(youtube, "download_audio", dl)
        monkeypatch.setattr(youtube, "proxy", lambda *a: (_ for _ in ()).throw(RuntimeError(why)))
    yield fail, calls
    db.x("DELETE FROM cache WHERE key LIKE 'yt%'")


def instead(bad):
    return c.get("/api/yt/instead", params={"bad": bad, "artist": "Artist", "title": "Song", "duration": "6:40"}).json()


def test_a_deleted_video_is_replaced_and_remembered(yt):
    fail, calls = yt
    fail("ERROR: [youtube] deadvideo01: Video unavailable. This video has been removed by the uploader")
    assert c.get("/api/stream/deadvideo01").status_code == 410
    out = instead("deadvideo01")
    assert out["gone"] and out["hit"]["id"] == "goodone0001"
    assert instead("deadvideo01,goodone0001")["hit"]["id"] == "goodone0002"
    assert instead("deadvideo01,goodone0001,goodone0002")["hit"] is None, "never a different song"
    assert c.get("/api/stream/deadvideo01").status_code == 410 and calls == ["deadvideo01"], "not asked again"
    c.get("/api/stream/goodone0001")
    assert c.get("/api/yt", params={"artist": "Artist", "title": "Song", "duration": "6:40"}).json()["id"] == "goodone0002"


@pytest.mark.parametrize("why", ["Sign in to confirm you’re not a bot", "This content isn't available, try again later.", "Requested format is not available", "HTTP Error 403"])
def test_being_refused_is_not_gone(yt, why):
    yt[0](why)
    assert c.get("/api/stream/alivevideo1").status_code == 502
    assert not instead("alivevideo1")["gone"]


def test_preview_must_be_the_same_track(monkeypatch):
    songs = [{"artistName": "Artist", "trackName": "Other", "previewUrl": "no"}, {"artistName": "Artist", "trackName": "Song", "previewUrl": "yes"}]
    monkeypatch.setattr(main.httpx, "get", lambda *a, **k: httpx.Response(200, json={"results": songs}))
    assert [p["url"] for p in c.get("/api/preview", params={"artist": "Artist", "title": "Song"}).json()] == ["yes"]
    assert c.get("/api/preview", params={"artist": "Nobody", "title": "Zzz"}).json() == []
