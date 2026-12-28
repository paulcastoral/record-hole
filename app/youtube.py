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


def ranked(artist, title, duration=None):
    """Every good match, best first."""
    key = f"yt2:{_norm(artist)}|{_norm(title)}|{duration or ''}"
    hit = db.cache_get(key, TTL)
    if hit is not None:
        return hit
    want, out = _secs(duration), []
    for r in raw_search(f"{artist} {title}"):
        hay = f'{r["title"]} {r.get("channel") or ""}'
        s = _sim(title, r["title"]) * 0.6 + _sim(artist, hay) * 0.4
        if want and r.get("duration"):
            off = abs(r["duration"] - want)
            s += 0.15 if off <= 10 else 0.05 if off <= 30 else -0.15 if off > 120 else 0
        if r.get("duration") and r["duration"] > 1500:   # skip hour-long mixes
            s -= 0.5
        if s >= 0.6:
            out.append({**r, "score": round(s, 2)})
    out.sort(key=lambda r: -r["score"])
    db.cache_put(key, out)
    return out


def best_match(artist, title, duration=None, skip=()):
    return next((r for r in ranked(artist, title, duration) if r["id"] not in skip and not is_gone(r["id"])), None)


# ------------------------------------------------------------------ videos that no longer exist
GONE_TTL = 60 * 60 * 24 * 7        # look again after a week


def is_gone(video_id):
    return bool(db.cache_get(f"ytgone:{video_id}", GONE_TTL))


def note_failure(video_id, error):
    """Remember a deleted, private or blocked video. YouTube merely refusing us right now doesn't count."""
    t = str(error).lower().replace("’", "'")
    if re.search(r"try again later|requested format|not a bot|confirm your age", t):
        return
    if re.search(r"video unavailable|private video|has been removed|no longer available|terminated|video is not available|not made this video available|does not exist|copyright", t):
        db.cache_put(f"ytgone:{video_id}", {"why": str(error)[:200]})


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


# ------------------------------------------------------------------ audio cache (fast scrubbing + pitch)
# Relaying YouTube byte ranges live is slow (every seek is a new throttled request), so deck mode downloads
# each track's audio once (yt-dlp fetches it in fast chunks) and serves it from local disk.
import os

AUDIO_DIR = os.environ.get("RECORDHOLE_AUDIO", os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "audio"))
AUDIO_MB = int(os.environ.get("RECORDHOLE_AUDIO_MB", "2000"))
_locks = {}
_locks_guard = threading.Lock()


def _lock_for(video_id):
    with _locks_guard:
        return _locks.setdefault(video_id, threading.Lock())


UNFINISHED = (".part", ".ytdl", ".temp", ".tmp")     # yt-dlp's work files, not playable yet


def cached_path(video_id):
    if not os.path.isdir(AUDIO_DIR):
        return None
    for f in os.listdir(AUDIO_DIR):
        if f.startswith(video_id + ".") and not f.endswith(UNFINISHED):
            return os.path.join(AUDIO_DIR, f)
    return None


def download_audio(video_id, dest_dir):
    """Download the best audio-only stream (no re-encode). Returns the file path."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio",
            "outtmpl": os.path.join(dest_dir, f"{video_id}.%(ext)s"), "max_filesize": 80_000_000}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)
        return ydl.prepare_filename(info)


def ensure_audio(video_id):
    """Path to this track's audio on disk, downloading it the first time (one download per track at a time)."""
    hit = cached_path(video_id)
    if hit:
        os.utime(hit)          # mark as recently used
        return hit
    with _lock_for(video_id):
        hit = cached_path(video_id)
        if hit:
            return hit
        os.makedirs(AUDIO_DIR, exist_ok=True)
        try:
            path = download_audio(video_id, AUDIO_DIR)
        except Exception as e:
            note_failure(video_id, e)
            raise
        if not os.path.exists(path):
            path = cached_path(video_id)
        if not path:
            raise RuntimeError("download failed")
        prune()
        return path


def prune(limit_mb=None):
    """Keep the cache under its size cap by deleting the least recently played tracks."""
    limit = (limit_mb or AUDIO_MB) * 1024 * 1024
    if not os.path.isdir(AUDIO_DIR):
        return
    files = [os.path.join(AUDIO_DIR, f) for f in os.listdir(AUDIO_DIR) if not f.endswith(".part")]
    files.sort(key=lambda f: os.stat(f).st_mtime)
    total = sum(os.path.getsize(f) for f in files)
    while files and total > limit:
        f = files.pop(0)
        total -= os.path.getsize(f)
        try:
            os.remove(f)
        except OSError:
            pass


def prefetch(video_id):
    if cached_path(video_id):
        return
    threading.Thread(target=lambda: _safe(ensure_audio, video_id), daemon=True).start()


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception:
        pass


CTYPES = {".m4a": "audio/mp4", ".mp4": "audio/mp4", ".webm": "audio/webm", ".opus": "audio/ogg", ".mp3": "audio/mpeg", ".wav": "audio/wav"}


def serve_file(path, range_header=None):
    """(status, headers, iterator) for a local file with HTTP Range support, so scrubbing is instant."""
    size = os.path.getsize(path)
    ctype = CTYPES.get(os.path.splitext(path)[1].lower(), "audio/mp4")
    start, end, status = 0, size - 1, 200
    if range_header and range_header.startswith("bytes="):
        a, _, b = range_header[6:].split(",")[0].partition("-")
        if a.strip():
            start = int(a); end = int(b) if b.strip() else size - 1
        elif b.strip():                      # suffix range: last N bytes
            start = max(0, size - int(b)); end = size - 1
        end = min(end, size - 1)
        if start > end or start >= size:
            return 416, {"Content-Range": f"bytes */{size}"}, iter([b""])
        status = 206
    headers = {"Content-Type": ctype, "Accept-Ranges": "bytes", "Content-Length": str(end - start + 1),
               "Cache-Control": "private, max-age=3600"}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    def body():
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk
    return status, headers, body()
