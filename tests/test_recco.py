import importlib.util

import httpx
import pytest

from test_e2e import c, wait  # noqa: F401 (sets up the temp database first)
from test_fixes import scan, uid  # noqa: F401
from app import analyze, main

spec = importlib.util.find_spec("app.analyze")
real = importlib.util.module_from_spec(spec)      # the untouched module: test_e2e switches the lookup off
spec.loader.exec_module(real)

DEEZER = [("Freeez", "I.O.U. (7\" Version)", "SEVEN", 227), ("Freeez", "I.O.U. (12\" Version)", "TWELVE", 525),
          ("Freeez", "I.O.U. (Dr Packer Extended Remix)", "PACKER", 473), ("Someone", "I.O.U.", "OTHER", 230)]


@pytest.fixture
def web(monkeypatch):
    has = {"SEVEN": (118.783, 2, 0), "TWELVE": (118.5, 11, 1), "PACKER": (122, 0, 0), "OTHER": (99, 0, 0)}
    asked = []

    def get(url, params=None, **k):
        if "deezer" in url:
            return httpx.Response(200, json={"data": [{"artist": {"name": a}, "title": t, "isrc": i, "duration": d, "link": "L"} for a, t, i, d in DEEZER]})
        asked.append(params["ids"])
        return httpx.Response(200, json={"content": [{"isrc": i, "tempo": has[i][0], "key": has[i][1], "mode": has[i][2]}
                                                     for i in params["ids"].split(",") if i in has]})
    monkeypatch.setattr(real.httpx, "get", get)
    return has, asked


def test_picks_the_right_version(web):
    has, _ = web
    r = real.find_recco("Freeez", "I.O.U.", "8:40")
    assert (r["bpm"], r["key"], r["source"]) == (118.5, "1B", "recco") and "12" in r["source_title"]
    assert real.find_recco("Freeez", "I.O.U.", "3:50")["key"] == "7A"
    assert real.find_recco("Freeez", "I.O.U.")["bpm"] == 118.8
    assert real.find_recco("Freeez", "I.O.U. (Dr Packer Extended Remix)", "7:53")["bpm"] == 122
    assert real.find_recco("Freeez", "I.O.U.", "15:00") is None, "nothing near that length"
    assert real.find_recco("Freeez", "I.O.U. (Dub)") is None
    del has["TWELVE"]
    assert real.find_recco("Freeez", "I.O.U.", "8:40") is None, "won't fall back to the 7\""


@pytest.mark.parametrize("answer", [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(503), httpx.Response(200, text="<html>"),
                                    httpx.Response(200, json={"error": {"code": 4}})])
def test_no_answer_is_not_no_match(monkeypatch, answer):
    monkeypatch.setattr(real.httpx, "get", lambda *a, **k: answer)
    with pytest.raises(real.LookupBusy) as e:
        real.find_recco("A", "B")
    assert e.value.wait == (7 if answer.status_code == 429 else None)


real_track = analyze.analyze_track
RES = {"bpm": 118.8, "alt_bpm": None, "key": "7A", "key_name": "D minor", "source": "recco", "source_title": "x", "source_url": "y"}


def test_scan_uses_recco_first_then_apple(uid, scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "RECCO_GAP", 0)
    monkeypatch.setattr(analyze, "find_recco", lambda a, t, length=None: RES if t != "Original Mix" else None)
    monkeypatch.setattr(analyze, "analyze_apple", lambda ap: {**RES, "bpm": 120.4, "source": "apple"})
    out = wait(c.post(f"/api/users/{uid}/scan", json={}).json())
    assert out["recco"] and out["apple"] and out["found"] == out["looked"] == out["recco"] + out["apple"]
    t = next(t for t in c.get(f"/api/users/{uid}/tracks").json()["tracks"] if t["bpm"] == "118.8")
    c.post(f"/api/users/{uid}/meta/{t['release_id']}?pos={t['position']}", json={"bpm": "118.5", "deck": True})
    assert c.get(f"/api/users/{uid}/scan").json()["by_source"]["recco"] == {"checked": 1, "close": 1}


def test_recco_down_carries_on_and_looks_again_later(uid, scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "RECCO_GAP", 0)
    monkeypatch.setattr(main, "RECCO_WAITS", (0,))
    calls = []

    def down(*a, **k):
        calls.append(1)
        raise analyze.LookupBusy("no")
    monkeypatch.setattr(analyze, "find_recco", down)
    monkeypatch.setattr(analyze, "analyze_apple", lambda ap: {**RES, "source": "apple"})
    out = wait(c.post(f"/api/users/{uid}/scan", json={}).json())
    assert out["recco_off"] and out["apple"] and out["missing"] and not out["stopped"] and len(calls) == 2
    monkeypatch.setattr(analyze, "find_recco", lambda *a, **k: RES)
    assert wait(c.post(f"/api/users/{uid}/scan", json={}).json())["recco"] == out["missing"]


def test_second_opinion_listens_to_the_audio(uid, scan, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(analyze, "analyze_track", lambda *a, **k: seen.append(k["listen"]) or RES)
    c.get(f"/api/users/{uid}/release/1003")
    for _ in range(2):
        wait(c.post(f"/api/users/{uid}/meta/1003/analyze?pos=A1", json={}).json())
    assert seen == [False, True]


def test_finds_a_key_when_the_bpm_is_already_there(uid, scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "RECCO_GAP", 0)
    no_key = {**RES, "bpm": 99.0, "key": None, "key_name": None}
    monkeypatch.setattr(analyze, "find_recco", lambda *a, **k: no_key)
    monkeypatch.setattr(analyze, "find_apple", lambda a, t: {"url": "u", "title": "t", "page": "p"})
    monkeypatch.setattr(analyze, "_download", lambda u, d: d)
    monkeypatch.setattr(analyze, "decode", lambda *a, **k: None)
    monkeypatch.setattr(analyze, "analyze_samples", lambda x: {"bpm": 61.0, "bpm_conf": 1, "tonic": "A", "scale": "minor", "key_conf": 1})
    monkeypatch.setattr(analyze, "analyze_track", real_track)
    meta = lambda pos: c.get("/api/meta/1003", params={"pos": pos}).json()
    c.get(f"/api/users/{uid}/release/1003")
    c.post(f"/api/users/{uid}/meta/1003?pos=A1", json={"bpm": "124", "key": ""})
    assert wait(c.post(f"/api/users/{uid}/meta/1003/analyze?pos=A1", json={}).json())["key_only"]
    m = meta("A1")
    assert (m["bpm"], m["bpm_ok"], m["key"], m["key_src"], m["key_ok"]) == ("124", True, "8A", "apple", False)
    assert wait(c.post(f"/api/users/{uid}/release/1003/analyze", json={}).json())["found"] == 1       # B1 had neither
    assert (meta("B1")["bpm"], meta("B1")["bpm_src"], meta("B1")["key"]) == ("99", "recco", "8A")


def test_scan_for_keys_only(uid, scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "RECCO_GAP", 0)
    t = c.get(f"/api/users/{uid}/tracks").json()["tracks"][0]
    at = f"{t['release_id']}?pos={t['position']}"
    c.post(f"/api/users/{uid}/meta/{at}", json={"bpm": "124", "key": ""})
    monkeypatch.setattr(analyze, "find_recco", lambda *a, **k: RES)
    out = wait(c.post(f"/api/users/{uid}/scan", json={"keys": True}).json())
    m = c.get(f"/api/meta/{at}").json()
    assert (out["looked"], out["found"], out["recco"]) == (1, 1, 1) and m["bpm"] == "124" and m["key"] == RES["key"]
    assert wait(c.post(f"/api/users/{uid}/scan", json={"keys": True}).json())["looked"] == 0
