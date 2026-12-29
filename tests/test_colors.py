import io

import httpx
from PIL import Image

from test_e2e import c  # noqa: F401 (sets up the temp database first)
from app import db, main


def test_colors_come_from_the_cover(monkeypatch):
    im = Image.new("RGB", (100, 100), "#d02020")
    im.paste("#f0e040", (0, 0, 100, 30))
    b = io.BytesIO()
    im.save(b, "PNG")
    asked = []
    monkeypatch.setattr(main.httpx, "get", lambda url, **k: asked.append(url) or httpx.Response(200, content=b.getvalue(), request=httpx.Request("GET", url)))
    db.cache_put("basic:990001", {"id": 990001, "thumb": "https://i.discogs.com/a.jpg"})
    for _ in range(2):
        got = c.get("/api/release/990001/colors").json()["colors"]
    assert [x["c"] for x in got[:2]] == ["#d02020", "#f0e040"] and got[0]["n"] == 0.7 and asked == ["https://i.discogs.com/a.jpg"]


def test_only_discogs_images_are_fetched(monkeypatch):
    monkeypatch.setattr(main.httpx, "get", lambda *a, **k: 1 / 0)
    for i, url in enumerate(["http://i.discogs.com/a.jpg", "https://evil.com/a.jpg", "https://evildiscogs.com/a", "https://i.discogs.com@192.168.8.1/a", ""]):
        db.cache_put(f"basic:{990100 + i}", {"id": 990100 + i, "thumb": url})
        assert c.get(f"/api/release/{990100 + i}/colors").status_code == 404
