"""Soulseek via slskd's REST API (e.g. slskd running on another machine at home).

Flow: start a search -> wait for responses -> rank audio files by your preferences -> enqueue a download.
slskd needs an API key with readwrite permission (set in slskd's config).
"""
import json
import os
import re
import time
from urllib.parse import quote

import httpx

from . import db

transport = None    # tests swap in an httpx.MockTransport
AUDIO = {"flac", "wav", "aiff", "aif", "alac", "m4a", "mp3", "ogg", "opus"}
LOSSLESS = {"flac", "wav", "aiff", "aif", "alac"}
DEFAULTS = {"url": "", "api_key": "", "formats": ["flac", "wav", "aiff", "mp3"], "min_bitrate": 320,
            "auto_got": True, "free_only": False}


class SlskError(ValueError):
    status = None      # slskd's HTTP status, when it answered


# ------------------------------------------------------------------ per-user settings
def get_cfg(uid):
    rows = {r["key"]: r["value"] for r in db.q("SELECT key, value FROM user_prefs WHERE user_id=? AND key LIKE 'slsk.%'", (uid,))}
    cfg = dict(DEFAULTS)
    for k in DEFAULTS:
        if f"slsk.{k}" in rows:
            cfg[k] = json.loads(rows[f"slsk.{k}"])
    return cfg


def set_cfg(uid, **vals):
    for k, v in vals.items():
        if k in DEFAULTS and v is not None:
            if k == "api_key":
                v = v.strip().strip('"').strip("'").strip()
            if k == "url":
                v = v.strip().rstrip("/")
                if v and not re.match(r"^https?://", v):
                    v = "http://" + v
            db.x("INSERT OR REPLACE INTO user_prefs(user_id, key, value) VALUES (?,?,?)", (uid, f"slsk.{k}", json.dumps(v)))
    return get_cfg(uid)


def public_cfg(cfg):
    return {**{k: v for k, v in cfg.items() if k != "api_key"}, "has_key": bool(cfg.get("api_key")),
            "configured": bool(cfg.get("url"))}


# ------------------------------------------------------------------ API
def _client(cfg):
    if not cfg.get("url"):
        raise SlskError("Soulseek isn't set up yet: add slskd's address under Digital crate → ⚙ Soulseek.")
    headers = {"X-API-Key": cfg["api_key"]} if cfg.get("api_key") else {}
    return httpx.Client(base_url=cfg["url"] + "/api/v0", headers=headers, timeout=20, transport=transport)


def _call(cfg, method, path, **kw):
    try:
        with _client(cfg) as c:
            r = c.request(method, path, **kw)
    except httpx.HTTPError as e:
        raise SlskError(f"Couldn't reach slskd at {cfg['url']} ({type(e).__name__}). Is it running, and is the address right?")
    if r.status_code == 401:
        raise SlskError("slskd refused the API key (401): it doesn't match a key slskd has loaded. Re-paste it here, and restart slskd after editing slskd.yml.")
    if r.status_code == 403:
        raise SlskError("slskd accepted the key but won't allow this (403): give the key role: readwrite in slskd.yml.")
    if r.status_code >= 400:
        err = SlskError(f"slskd said {r.status_code}: {r.text[:160]}")
        err.status = r.status_code
        raise err
    return r.json() if r.content else {}


def test(cfg):
    try:
        app = _call(cfg, "GET", "/application")
    except SlskError as e:
        if "(403)" not in str(e):
            raise
        _call(cfg, "GET", "/transfers/downloads")     # some keys can't read /application but can do everything we need
        return {"ok": True, "version": None, "connected": None}
    ver = app.get("version") if isinstance(app, dict) else None
    if isinstance(ver, dict):
        ver = ver.get("full") or ver.get("current")
    server = app.get("server", {}) if isinstance(app, dict) else {}
    return {"ok": True, "version": ver, "connected": server.get("isConnected", server.get("state"))}


def search(cfg, query, artist="", title="", timeout_s=20, progress=lambda m: None, sleep=time.sleep):
    s = _call(cfg, "POST", "/searches", json={"searchText": query, "searchTimeout": timeout_s * 1000,
                                              "filterResponses": True, "minimumResponseFileCount": 1, "responseLimit": 200})
    sid = s.get("id")
    deadline = time.time() + timeout_s + 6
    while time.time() < deadline:
        st = _call(cfg, "GET", f"/searches/{sid}")
        progress(f"Searching Soulseek… {st.get('responseCount', 0)} users answered")
        if st.get("isComplete"):
            break
        sleep(1.5)
    else:
        # slskd only hands over results once a search has ended, and a popular one can run on for minutes. Stop it, then collect.
        _call(cfg, "PUT", f"/searches/{sid}")
        for _ in range(8):
            if _call(cfg, "GET", f"/searches/{sid}").get("isComplete"):
                break
            sleep(0.5)
    responses = _call(cfg, "GET", f"/searches/{sid}/responses")
    try:
        _call(cfg, "DELETE", f"/searches/{sid}")       # don't fill up slskd's search page
    except SlskError:
        pass
    return rank(cfg, responses, artist, title)


def _tokens(s):
    return {w for w in re.split(r"[^a-z0-9]+", re.sub(r"['’]", "", (s or "").lower())) if len(w) > 1}


def rank(cfg, responses, artist="", title=""):
    want = _tokens(title) | _tokens(artist)
    fmts = [f.lower() for f in cfg.get("formats") or DEFAULTS["formats"]]
    out = []
    for resp in responses or []:
        for f in resp.get("files") or []:
            if f.get("isLocked"):
                continue
            path = f.get("filename") or ""
            ext = (f.get("extension") or os.path.splitext(path)[1].lstrip(".")).lower()
            if ext not in AUDIO:
                continue
            if fmts and ext not in fmts and not (ext == "aif" and "aiff" in fmts):
                continue
            br = f.get("bitRate")
            if ext not in LOSSLESS and br and cfg.get("min_bitrate") and br < cfg["min_bitrate"]:
                continue
            free = bool(resp.get("hasFreeUploadSlot"))
            if cfg.get("free_only") and not free:
                continue
            parts = [x for x in re.split(r"[\\/]", path) if x]
            name, folder = parts[-1], (parts[-2] if len(parts) > 1 else "")
            hay = _tokens(name) | _tokens(folder)
            match = len(want & hay) / max(len(want), 1) if want else 0.5
            fmt_rank = fmts.index(ext) if ext in fmts else (fmts.index("aiff") if ext == "aif" and "aiff" in fmts else len(fmts))
            score = match * 60 + (len(fmts) - fmt_rank) * 6 + (8 if free else 0) \
                - min(resp.get("queueLength") or 0, 50) * 0.3 + min((resp.get("uploadSpeed") or 0) / 1_000_000, 10)
            out.append({"username": resp.get("username"), "filename": path, "name": name, "folder": folder,
                        "ext": ext, "size": f.get("size"), "bitrate": br, "sample_rate": f.get("sampleRate"),
                        "bit_depth": f.get("bitDepth"), "length": f.get("length"), "free_slot": free,
                        "queue": resp.get("queueLength"), "speed": resp.get("uploadSpeed"),
                        "match": round(match, 2), "score": round(score, 1)})
    out.sort(key=lambda x: -x["score"])
    return out[:80]


def enqueue(cfg, username, files):
    """files: [{"filename", "size"}]"""
    _call(cfg, "POST", f"/transfers/downloads/{quote(username, safe='')}", json=[{"filename": f["filename"], "size": f["size"]} for f in files])
    return True


def status(cfg, username, filename):
    try:
        data = _call(cfg, "GET", f"/transfers/downloads/{quote(username, safe='')}")
    except SlskError as e:
        if e.status == 404:         # nothing from this user any more (cleared in slskd)
            return "gone", None
        raise
    for d in (data.get("directories") or []) if isinstance(data, dict) else []:
        for f in d.get("files") or []:
            if f.get("filename") == filename:
                state = f.get("state") or ""
                pct = f.get("percentComplete") or 0
                if "Succeeded" in state:
                    return "done", 100
                if any(x in state for x in ("Errored", "Rejected", "Cancelled", "TimedOut", "Failed")):
                    return "failed", pct
                if "InProgress" in state:
                    return "downloading", pct
                return "queued", pct
    return "gone", None
