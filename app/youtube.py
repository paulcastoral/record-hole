"""Find the full track on YouTube for playback (embedded player; nothing is downloaded).

Used when Discogs doesn't link a video for a track. Picks the best of the top results by
title, artist and (when known) length, and caches the answer so each track is searched once.
"""
import difflib
import re

from . import db

TTL = 60 * 60 * 24 * 30


def _norm(s):
    s = re.sub(r"\(official.*?\)|\[official.*?\]|official (music )?video|official audio|\bhd\b|\bhq\b", " ", (s or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _sim(a, b):
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if a in b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _secs(d):
    m = re.match(r"^(\d+):(\d{2})$", str(d or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def raw_search(query, n=6):
    """yt-dlp flat search: ids, titles, durations, channels. No downloads."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    return [{"id": e.get("id"), "title": e.get("title"), "duration": e.get("duration"),
             "channel": e.get("channel") or e.get("uploader")} for e in info.get("entries") or [] if e.get("id")]


def best_match(artist, title, duration=None, record=None):
    key = f"yt:{_norm(artist)}|{_norm(title)}|{duration or ''}"
    hit = db.cache_get(key, TTL)
    if hit is not None:
        return hit or None
    results = raw_search(f"{artist} {title}")
    want = _secs(duration)
    best, score = None, 0.0
    for r in results:
        hay = f'{r["title"]} {r.get("channel") or ""}'
        s = _sim(title, r["title"]) * 0.6 + _sim(artist, hay) * 0.4
        if want and r.get("duration"):
            off = abs(r["duration"] - want)
            s += 0.15 if off <= 10 else 0.05 if off <= 30 else -0.15 if off > 120 else 0
        if r.get("duration") and r["duration"] > 1500:   # skip hour-long mixes
            s -= 0.5
        if s > score:
            best, score = r, s
    out = {**best, "score": round(score, 2)} if best and score >= 0.6 else {}
    db.cache_put(key, out)
    return out or None


# ------------------------------------------------------------------ deck mode: stream audio through this server
# Needed for real pitch control: the embedded YouTube player only does coarse, key-locked speed steps.
import threading
import time as _time

import httpx

transport = None      # tests swap in an httpx.MockTransport
_urls = {}            # video id -> (direct audio url, headers, content type, expires)
_urls_lock = threading.Lock()


def resolve_audio(video_id):
    with _urls_lock:
        hit = _urls.get(video_id)
        if hit and hit[3] > _time.time():
            return hit
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "format": "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    ext = info.get("ext") or "m4a"
    ctype = {"m4a": "audio/mp4", "webm": "audio/webm", "mp3": "audio/mpeg"}.get(ext, "audio/mp4")
    entry = (info["url"], info.get("http_headers") or {}, ctype, _time.time() + 60 * 60 * 3)
    with _urls_lock:
        _urls[video_id] = entry
    return entry


def proxy(video_id, range_header=None):
    """Returns (status, headers, byte iterator) for the browser's <audio> element, with Range support for seeking."""
    url, headers, ctype, _ = resolve_audio(video_id)
    req_headers = dict(headers)
    if range_header:
        req_headers["Range"] = range_header
    client = httpx.Client(timeout=30, follow_redirects=True, transport=transport)
    resp = client.send(client.build_request("GET", url, headers=req_headers), stream=True)
    if resp.status_code >= 400:
        resp.close(); client.close()
        with _urls_lock:
            _urls.pop(video_id, None)     # stale link: resolve fresh next time
        raise RuntimeError(f"YouTube returned {resp.status_code}")
    out = {"Content-Type": ctype, "Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    for h in ("Content-Length", "Content-Range"):
        if resp.headers.get(h):
            out[h] = resp.headers[h]

    def body():
        try:
            for chunk in resp.iter_bytes(64 * 1024):
                yield chunk
        finally:
            resp.close(); client.close()
    return resp.status_code, out, body()
