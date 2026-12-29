import re
import socket
import threading

import pytest

from test_e2e import c, wait  # noqa: sets up the temp database first
from app import db, labels, main

REC = {"id": 12345678, "artist": "Farren Laen (2)", "title": "Attention", "label": "Laen Disc", "catno": "L1", "year": 2020, "tracklist": [
    {"position": "A", "title": "This World", "bpm": "124.6", "key": "8A"}, {"position": "B1", "title": "恋", "artist": "YMO", "bpm": None, "key": None}]}


def test_rows():
    a, b = labels.rows_for(REC, "musical")
    assert (a["bpm"], a["key"], a["title"]) == ("125", "Am", "This World")
    assert (b["bpm"], b["key"], b["title"]) == ("", "", "YMO – 恋")


@pytest.mark.parametrize("size", [(4, 6), (4, 2), (4, 1), (3.5, 1.4), (3, 1), (2.25, 1.25), (1, 1), (8, 1)])
@pytest.mark.parametrize("n", [0, 1, 7, 60])
def test_any_size_and_any_number_of_tracks(size, n):
    rec = {**REC, "tracklist": [{"position": f"A{i}", "title": "A long title " * 3, "bpm": "120", "key": "12A"} for i in range(n)]}
    im = labels.render(rec, *size, qr=size != (1, 1))
    assert im.mode == "1" and im.size == (round(size[0] * 203), round(size[1] * 203))
    assert labels.for_printer(im).width <= labels.HEAD


def test_genres_go_under_the_code():
    assert labels.genres({"styles": ["House", "Disco"], "genres": ["Electronic"]}) == ["House", "Disco"]
    assert labels.genres({"styles": [], "genres": ["Rock"]}) == ["Rock"]
    for size in ((4, 2), (3.5, 1.4), (4, 6), (2.25, 1.25)):
        for styles in (["House"], ["Drum n Bass", "Folk, World, & Country", "Leftfield", "Experimental", "Synth-pop", "Italo-Disco"]):
            a, b = (labels.render({**REC, "styles": s}, *size) for s in ([], styles))
            assert a.size == b.size and a.tobytes() != b.tobytes(), (size, styles)


def test_missing_year_or_label():
    for gone in ({"year": 0}, {"year": None}, {"label": None, "catno": "none"}, {"year": None, "label": None, "catno": None}, {"label": "L" * 200}):
        assert labels.render({**REC, **gone}, 4, 2).size == (812, 406)


def test_zpl_is_the_same_picture():
    im = labels.render(REC, 2.25, 1.25)               # 457 dots: not a whole number of bytes
    z = labels.zpl(im, 3).decode()
    total, row, data = re.search(r"\^GFA,(\d+),\d+,(\d+),([0-9A-F]+)\^FS\^PQ3\^XZ", z).groups()
    raw, row = bytes.fromhex(data), int(row)
    assert len(raw) == int(total) == row * im.height
    for y in range(im.height):
        for x in range(row * 8):
            black = raw[y * row + x // 8] >> (7 - x % 8) & 1
            assert black == (x < im.width and im.getpixel((x, y)) == 0)


def test_print_over_the_network_and_settings():
    uid = db.x("INSERT INTO users(name, username, token) VALUES('Lab', 'lab', 'x')")
    got = []
    srv = socket.create_server(("127.0.0.1", 0))

    def printer():
        s, _ = srv.accept()
        while b := s.recv(65536):
            got.append(b)
    t = threading.Thread(target=printer, daemon=True)
    t.start()
    at = f"127.0.0.1:{srv.getsockname()[1]}"
    assert c.post(f"/api/users/{uid}/release/1003/label/print", json={"w": 3, "h": 2, "printer": at, "copies": 2}).json()["ok"]
    t.join(5)
    srv.close()
    assert b"".join(got).startswith(b"^XA^PW609^LL406") and b"^PQ2" in b"".join(got)
    for bad in (at, "", "/etc/passwd", "/dev/usb/lp9"):
        r = c.post(f"/api/users/{uid}/release/1003/label/print", json={"printer": bad})
        assert r.status_code == 400 and r.json()["detail"]
    for kind, start in (("png", b"\x89PNG"), ("pdf", b"%PDF"), ("zpl", b"^XA")):
        assert c.get(f"/api/users/{uid}/release/1003/label.{kind}?w=3.5&h=1.4").content.startswith(start)
    assert c.get(f"/api/users/{uid}/release/1003/label.png?w=99").status_code == 422
    c.put(f"/api/users/{uid}/label-cfg", json={"w": 3, "h": 1, "printer": "192.168.8.50"})
    assert c.get(f"/api/users/{uid}/label-cfg").json()["w"] == 3
    c.delete(f"/api/users/{uid}")


def test_finding_missing_bpms_keeps_what_is_there(monkeypatch):
    from app import analyze
    uid = db.x("INSERT INTO users(name, username, token) VALUES('Lab', 'lab', 'x')")
    db.x("DELETE FROM track_meta WHERE release_id=1003")
    c.get(f"/api/users/{uid}/release/1003")
    main.set_meta(1003, "A1", uid, bpm="118.7", bpm_src="scan", bpm_ok=0)       # a BPM but no key
    monkeypatch.setattr(analyze, "analyze_track", lambda *a, **k: {"bpm": 90.0, "alt_bpm": None, "key": "8A", "key_name": "A minor",
                                                              "source": "apple", "source_title": "x", "source_url": "y"})
    out = wait(c.post(f"/api/users/{uid}/release/1003/analyze", json={}).json())
    ts = {t["position"]: t for t in c.get(f"/api/users/{uid}/release/1003").json()["tracklist"]}
    assert out["found"] == len(ts) and (ts["A1"]["bpm"], ts["A1"]["key"]) == ("118.7", "8A")
    db.x("DELETE FROM track_meta WHERE release_id=1003")
    c.delete(f"/api/users/{uid}")


def test_nudge_moves_but_never_cuts():
    im = labels.render(REC, 4, 2)
    box = lambda i: i.convert("L").point(lambda p: 255 - p).getbbox()
    a, b = box(im), box(labels.nudge(im, -0.1, 0.05))
    assert (b[0] - a[0], b[1] - a[1]) == (-20, 10) and b[2] - b[0] == a[2] - a[0]
    ink = lambda i: sum(bin(b).count("1") for b in bytes.fromhex(re.search(rb"\^GFA,\d+,\d+,\d+,([0-9A-F]+)", labels.zpl(i))[1].decode()))
    assert ink(labels.nudge(im, -0.1, 0.05)) == ink(im), "the strip it moved away from stays blank on paper"
    far = box(labels.nudge(im, -0.5, 0.5))
    assert far[0] == 0 and far[3] == im.height and far[2] - far[0] == a[2] - a[0]
    uid = db.x("INSERT INTO users(name, username, token) VALUES('N', 'n', 'x')")
    db.x("INSERT INTO user_prefs(user_id, key, value) VALUES (?, 'label', ?)", (uid, '{"w": 3, "h": 2, "printer": "mac:a"}'))
    assert c.get(f"/api/users/{uid}/label-cfg").json()["x"] == -0.12, "settings saved before this get the correction"
    c.delete(f"/api/users/{uid}")
