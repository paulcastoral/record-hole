"""Bandcamp search and release pages for the Bandcamp tab.

Bandcamp has no public API for this, so we read the same JSON the website uses:
- search: the site's own search box endpoint (bcsearch_public_api)
- releases: the album/track page, which embeds its data as JSON (data-tralbum + ld+json)

Everything is cached in the shared cache table. Stream links on release pages expire,
so those are re-read after STREAM_TTL; the rest of a release is kept for RELEASE_TTL.
If Bandcamp changes its pages, this is the only file that should need fixing.
"""
import hashlib
import html
import json
import re
import threading
import time
from urllib.parse import urlparse

import httpx

from . import db

SEARCH_URL = "https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic"
SEARCH_TTL = 60 * 60 * 6
RELEASE_TTL = 60 * 60 * 24 * 7
STREAM_TTL = 60 * 30
MIN_GAP = 1.0                      # seconds between requests to Bandcamp, so we stay polite
UA = "RecordHole/1.0 (+https://github.com/paulcastoral/record-hole)"      # say who we are; never pose as a browser

transport = None                   # tests swap in a fake (see tests/fake_bandcamp.py)
_gate = threading.Lock()
_last = [0.0]

KINDS = {"album": "a", "track": "t", "artist": "b", "label": "b", "all": ""}


class BandcampError(ValueError):      # ValueError: background jobs show the message cleanly
    pass


def _check_blocked(r):
    """Bandcamp shows automated clients a "Client Challenge" page, usually with status 200.
    We take that as a no: report it, and don't retry or cache it."""
    if r.status_code in (403, 429) or re.search(r"<title>\s*Client Challenge\s*</title>", r.text[:5000], re.I):
        raise BandcampError("Bandcamp is blocking automated requests from this server (its bot check)")


def _client():
    return httpx.Client(transport=transport, timeout=15, follow_redirects=True,
                        headers={"User-Agent": UA, "Accept-Language": "en"})


def _polite():
    with _gate:
        wait = _last[0] + MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()


# ---------------------------------------------------------------- which URLs we'll fetch
# The server only fetches Bandcamp pages: *.bandcamp.com, plus custom domains (label.com)
# that turned up in Bandcamp's own search results.

def _host(url):
    try:
        p = urlparse(url)
    except ValueError:
        return None
    return p.hostname.lower() if p.scheme == "https" and p.hostname else None


def _remember_host(url):
    h = _host(url)
    if h and not h.endswith(".bandcamp.com"):
        hosts = set(db.cache_get("bc:hosts") or [])
        if h not in hosts:
            db.cache_put("bc:hosts", sorted(hosts | {h}))


def allowed(url):
    h = _host(url)
    if not h:
        return False
    return h == "bandcamp.com" or h.endswith(".bandcamp.com") or h in set(db.cache_get("bc:hosts") or [])


def _clean_url(url):
    p = urlparse(url)
    return f"https://{p.hostname.lower()}{p.path.rstrip('/')}"


# ---------------------------------------------------------------- search

def _img(x):
    return x.get("img") or (f"https://f4.bcbits.com/img/a{x['art_id']}_9.jpg" if x.get("art_id") else "")


def normalize_hit(x):
    t = x.get("type")
    url = x.get("item_url_path") or x.get("item_url_root") or ""
    if t == "b":
        kind = "label" if x.get("is_label") else "artist"
        return {"kind": kind, "name": x.get("name") or "", "url": url, "image": _img(x),
                "location": x.get("location") or "", "genre": x.get("genre_name") or x.get("genre") or "",
                "tags": x.get("tag_names") or []}
    if t in ("a", "t"):
        return {"kind": "album" if t == "a" else "track", "title": x.get("name") or "",
                "artist": x.get("band_name") or "", "album": x.get("album_name") or "",
                "url": url, "image": _img(x), "tags": x.get("tag_names") or []}
    return None


def search(q, kind="album"):
    q = (q or "").strip()
    if not q:
        return []
    kind = kind if kind in KINDS else "album"
    key = f"bc:search:{kind}:{q.lower()}"
    hit = db.cache_get(key, SEARCH_TTL)
    if hit is not None:
        return hit
    _polite()
    try:
        with _client() as c:
            r = c.post(SEARCH_URL, json={"search_text": q, "search_filter": KINDS[kind], "full_page": True, "fan_id": None})
        _check_blocked(r)
        r.raise_for_status()
        raw = (r.json().get("auto") or {}).get("results") or []
    except BandcampError:
        raise
    except (httpx.HTTPError, ValueError) as e:
        raise BandcampError(f"Bandcamp search failed: {str(e)[:120]}")
    out = []
    for x in raw:
        n = normalize_hit(x)
        if not n or not n["url"]:
            continue
        if kind in ("artist", "label") and n["kind"] != kind:
            continue
        _remember_host(n["url"])
        out.append(n)
    db.cache_put(key, out)
    return out


# ---------------------------------------------------------------- release pages

def _dur(secs):
    try:
        s = int(round(float(secs)))
    except (TypeError, ValueError):
        return ""
    return f"{s // 60}:{s % 60:02d}" if s > 0 else ""


def _ldjson(page):
    for m in re.finditer(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") in ("MusicAlbum", "MusicRecording", "Product"):
            return d
    return {}


def _attr_json(page, name):
    m = re.search(rf'data-{name}="([^"]*)"', page)
    if not m:
        return {}
    try:
        return json.loads(html.unescape(m.group(1)))
    except ValueError:
        return {}


def _name(x):
    return (x or {}).get("name") if isinstance(x, dict) else (x or None)


def _year(*dates):
    for d in dates:
        m = re.search(r"\b(19|20)\d{2}\b", str(d or ""))
        if m:
            return int(m.group(0))
    return None


def parse_release(page, url):
    """Album or track page -> (record, {position: stream url}). Record matches the shape the player uses."""
    tr = _attr_json(page, "tralbum")
    ld = _ldjson(page)
    if not tr and not ld:
        raise BandcampError("That doesn't look like a Bandcamp release page")
    cur = tr.get("current") or {}
    artist = tr.get("artist") or _name(ld.get("byArtist")) or ""
    publisher = _name(ld.get("publisher")) or ""
    releases = ld.get("albumRelease") or []
    if isinstance(releases, dict):
        releases = [releases]
    label = next((_name(r.get("recordLabel")) for r in releases if _name(r.get("recordLabel"))), None)
    if not label and publisher and publisher.lower() != artist.lower():
        label = publisher                       # released from a label's Bandcamp page
    catno = next((r.get("catalogNumber") for r in releases if r.get("catalogNumber")), "") or ""
    tags = ld.get("keywords") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    art = tr.get("art_id")
    cover = ld.get("image") or (f"https://f4.bcbits.com/img/a{art}_10.jpg" if art else "")
    if isinstance(cover, list):
        cover = cover[0] if cover else ""

    tracks, files = [], {}
    for i, t in enumerate(tr.get("trackinfo") or [], 1):
        pos = str(t.get("track_num") or i)
        stream = ((t.get("file") or {}).get("mp3-128")) or ""
        if stream.startswith("//"):
            stream = "https:" + stream
        t_artist = t.get("artist") if t.get("artist") and t.get("artist") != artist else ""
        tracks.append({"position": pos, "title": t.get("title") or "", "artist": t_artist,
                       "duration": _dur(t.get("duration")), "streamable": bool(stream)})
        if stream:
            files[pos] = stream

    clean = _clean_url(url)
    rec = {
        "id": "bc" + hashlib.sha1(clean.encode()).hexdigest()[:12],
        "source": "bandcamp",
        "kind": "track" if "/track/" in clean else "album",
        "title": cur.get("title") or ld.get("name") or "",
        "artist": artist,
        "label": label or "",
        "catno": catno,
        "year": _year(cur.get("release_date"), ld.get("datePublished"), cur.get("publish_date")),
        "tags": [t for t in tags if t][:12],
        "cover": cover, "thumb": cover.replace("_10.jpg", "_9.jpg") if cover else "",
        "uri": clean,
        "tracklist": tracks,
    }
    return rec, files


def _fetch_release(url):
    if not allowed(url):
        raise BandcampError("Only Bandcamp pages can be opened here")
    _polite()
    try:
        with _client() as c:
            r = c.get(url)
        _check_blocked(r)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise BandcampError(f"Couldn't open that Bandcamp page: {str(e)[:120]}")
    rec, files = parse_release(r.text, str(r.url))
    db.cache_put(f"bc:rel:{_clean_url(url)}", {"rec": rec, "files": files, "at": time.time()})
    return rec, files


def release(url):
    """A release with its tracklist (stream links stay on the server)."""
    hit = db.cache_get(f"bc:rel:{_clean_url(url)}", RELEASE_TTL) if allowed(url) else None
    if hit:
        return hit["rec"]
    return _fetch_release(url)[0]


def stream_url(url, pos):
    """A fresh mp3 link for one track. Re-reads the page if our copy of the link may have expired."""
    hit = db.cache_get(f"bc:rel:{_clean_url(url)}", STREAM_TTL) if allowed(url) else None
    files = hit["files"] if hit else _fetch_release(url)[1]
    if str(pos) not in files:
        raise BandcampError("That track can't be streamed on Bandcamp")
    return files[str(pos)]


# ---------------------------------------------------------------- BPM & key, saved per track
# Bandcamp has no BPM data, so every track we analyze (or someone types in) is saved here with
# enough detail to list and play it later. That builds up your own BPM catalog of Bandcamp tracks.

def _num(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def track_meta(row):
    if not row:
        return {"bpm": None, "key": None}
    return {"bpm": f'{row["bpm"]:g}' if row["bpm"] else None, "alt_bpm": f'{row["alt_bpm"]:g}' if row["alt_bpm"] else None,
            "key": row["mkey"], "key_name": row["key_name"], "bpm_ok": bool(row["bpm_ok"]), "bpm_src": row["src"]}


def with_meta(rec):
    rows = {r["position"]: r for r in db.q("SELECT * FROM bc_tracks WHERE url=?", (rec["uri"],))}
    return {**rec, "tracklist": [{**t, **track_meta(rows.get(t["position"]))} for t in rec["tracklist"]]}


def save_meta(url, pos, **vals):
    rec = release(url)
    t = next((t for t in rec["tracklist"] if t["position"] == str(pos)), None)
    if not t:
        raise BandcampError("No such track on that release")
    db.x("""INSERT INTO bc_tracks(url, position, title, artist, release_title, label, catno, cover, duration, tags)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(url, position) DO UPDATE SET title=excluded.title, artist=excluded.artist,
              release_title=excluded.release_title, label=excluded.label, catno=excluded.catno,
              cover=excluded.cover, duration=excluded.duration, tags=excluded.tags""",
         (rec["uri"], t["position"], t["title"], t["artist"] or rec["artist"], rec["title"], rec["label"], rec["catno"],
          rec["thumb"] or rec["cover"], t["duration"], json.dumps(rec["tags"])))
    if vals:
        db.x(f"UPDATE bc_tracks SET {', '.join(f'{k}=?' for k in vals)}, updated_at=? WHERE url=? AND position=?",
             (*vals.values(), time.time(), rec["uri"], t["position"]))
    return track_meta(db.q1("SELECT * FROM bc_tracks WHERE url=? AND position=?", (rec["uri"], t["position"])))


def analyze_track(url, pos, overwrite=False, progress=lambda m: None):
    """Detect BPM + key from the Bandcamp audio itself and save it. Values a person typed in are kept
    unless overwrite is set."""
    from . import analyze
    url = _clean_url(url)
    cur = db.q1("SELECT * FROM bc_tracks WHERE url=? AND position=?", (url, str(pos)))
    res = analyze.analyze_url(stream_url(url, pos), progress)
    vals = {"mkey": res.get("key"), "key_name": res.get("key_name")}
    if overwrite or not (cur and cur["bpm_ok"]):
        vals.update(bpm=res["bpm"], alt_bpm=res.get("alt_bpm"), bpm_ok=0, src="bandcamp")
    return save_meta(url, pos, **vals)


def set_manual(url, pos, bpm=None, key=None):
    """Typed in by a person: counts as confirmed. "" clears."""
    vals = {}
    if bpm is not None:
        vals.update(bpm=_num(bpm), alt_bpm=None, bpm_ok=1 if _num(bpm) else 0, src="manual" if _num(bpm) else None)
    if key is not None:
        vals.update(mkey=key.strip().upper() or None, key_name=None)
    return save_meta(_clean_url(url), pos, **vals)


def similar(bpm, tol=0.04, exclude=None, limit=30):
    """Saved tracks you could mix into something at `bpm`: within tol (0.04 = ±4%), counting half and
    double time. Closest first. `pitch` is the % to pitch the track to land on `bpm`."""
    target = _num(bpm)
    if not target:
        return []
    out = []
    for r in db.q("SELECT * FROM bc_tracks WHERE bpm IS NOT NULL"):
        if exclude and (r["url"], r["position"]) == exclude:
            continue
        mult, eff = min(((m, r["bpm"] * m) for m in (1, 2, 0.5)), key=lambda x: abs(x[1] - target))
        diff = abs(eff - target) / target
        if diff > tol:
            continue
        out.append({"url": r["url"], "position": r["position"], "title": r["title"], "artist": r["artist"],
                    "release": r["release_title"], "label": r["label"], "catno": r["catno"], "cover": r["cover"],
                    "duration": r["duration"], "tags": json.loads(r["tags"] or "[]"), **track_meta(r),
                    "time": {1: "", 2: "double time", 0.5: "half time"}[mult],
                    "pitch": round((target / eff - 1) * 100, 1), "_d": diff})
    out.sort(key=lambda x: x["_d"])
    for x in out:
        x.pop("_d")
    return out[:limit]


def stats():
    return {"tracks": db.q1("SELECT COUNT(*) n FROM bc_tracks WHERE bpm IS NOT NULL")["n"]}
