"""The Decks tab: what's on two real turntables right now, and which of your records go with it.

A small helper (app/helper/record_hole_decks.py) runs on the computer the mixer is plugged into and posts readings here.
Everything about a deck lives in this process, not in a page, so a phone and a laptop with the tab open show the same
thing and a BPM is only ever saved once. Pages follow along over server-sent events.
"""
import asyncio
import collections
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import attention, db

router = APIRouter()


class NotReadings(logging.Filter):
    """The helper posts five times a second; keep that out of the server's log."""

    def filter(self, record):
        return "/decks/readings" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(NotReadings())
HELPER = os.path.join(os.path.dirname(__file__), "helper", "record_hole_decks.py")
HELPER_GONE = 4        # seconds without a post before the helper counts as stopped
WATCHED = 4            # a page looked in this recently: worth working for
FORGET_RESET = 20      # nobody watching for this long: "reset is on" can't be trusted any more
TICK = 0.05

ROOMS, ROOMS_LOCK = {}, threading.Lock()


# ------------------------------------------------------------------ state
def blank_deck():
    return {"track": None, "cued": None, "last": None, "reset": False, "times": 1.0, "steady": None, "speed": None, "live": False,
            "saved": None, "tried": False, "note": "", "pick": [], "unknown": None, "wrong": None, "learned": 0}


class Room:
    def __init__(self, uid):
        self.uid, self.lock = uid, threading.RLock()
        self.version, self.seq = 0, 0
        self.readings = collections.deque(maxlen=60)       # (seq, reading) for the pages
        self.take = collections.deque(maxlen=9000)         # half an hour of (time, gap) for Replay
        self.decks = [blank_deck(), blank_deck()]
        self.hist = [[], []]
        self.lifts, self.found = None, [None, None]
        self.helper, self.helper_at, self.status = None, 0.0, None
        self.watched_at = 0.0
        row = db.q1("SELECT value FROM user_prefs WHERE user_id=? AND key='decks'", (uid,))
        self.prefs = {"auto": False, "shazam": True, "range": 8, "octave": False, "fits": False, **(json.loads(row["value"]) if row else {})}

    def changed(self):
        self.version += 1

    def on(self):
        return time.time() - self.helper_at < HELPER_GONE

    def active(self):
        return time.time() - self.watched_at < WATCHED


def room(uid):
    with ROOMS_LOCK:
        if uid not in ROOMS:
            from .main import user_or_404
            user_or_404(uid)
            ROOMS[uid] = Room(uid)
        return ROOMS[uid]


def describe(ref):
    """What a page needs to show a track, with its BPM as it is in the database now."""
    from .main import track_info
    if not ref:
        return None
    rid, pos = ref
    c, t = track_info(rid, pos)
    m = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
    tl = [x["position"] for x in c.get("tracklist") or [] if x.get("position")]
    at = tl.index(pos) if pos in tl else -1
    return {"release_id": rid, "position": pos, "title": (t or {}).get("title") or pos, "artist": (t or {}).get("artist") or c.get("artist"),
            "record": c.get("title"), "record_artist": c.get("artist"), "catno": c.get("catno"), "thumb": c.get("thumb"), "label": c.get("label"),
            "bpm": m["bpm"] if m else None, "bpm_ok": bool(m and m["bpm_ok"]), "key": m["mkey"] if m else None,
            "next": tl[at + 1] if 0 <= at < len(tl) - 1 else None}


def view(r):
    """The whole tab, for a page."""
    with r.lock:
        out = {"helper": r.on(), "status": r.status, "prefs": dict(r.prefs), "decks": []}
        for d in r.decks:
            t = describe(d["track"])
            hint = disagree(t, d["steady"] * d["times"]) if t and d["steady"] else ""
            out["decks"].append({"track": t, "cued": describe(d["cued"]), "last": None if d["track"] else describe(d["last"]),
                                 "reset": d["reset"], "times": d["times"], "steady": d["steady"], "speed": d["speed"], "live": d["live"],
                                 "saved": d["saved"], "note": d["note"], "hint": hint, "pick": [describe(p) for p in d["pick"]],
                                 "unknown": d["unknown"], "learned": d["learned"]})
        return out


# ------------------------------------------------------------------ words
def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if not unicodedata.combining(c))


def _words(s):
    s = re.sub(r"[.'’]", "", re.sub(r"[(\[].*?[)\]]", " ", _fold(s)))
    return [w for w in re.split(r"[^\w]+", s) if w and w not in ("the", "a", "and", "feat", "ft")]


def _share(a, b):
    return sum(w in b for w in a) / min(len(a), len(b)) if a and b else 0


def in_library(rows, title, artist):
    """Tracks you own that Shazam's answer could be."""
    tw, aw = _words(title), _words(artist)
    out = []
    for t in rows:
        w = _words(t["title"])
        if w and tw and _share(tw, w) >= 0.99 and min(len(tw), len(w)) / max(len(tw), len(w)) >= 0.5 and _share(aw, _words(t["artist"])) >= 0.6:
            out.append((t["release_id"], t["position"]))
    return out[:4]


def disagree(t, bpm):
    """Why a scanned BPM and the deck don't match, or ''. Confirmed BPMs aren't questioned."""
    scan = attention.number(t["bpm"])
    if not scan or t["bpm_ok"]:
        return ""
    near = lambda a, b: abs(a - b) <= max(1.5, b * 0.015)
    if near(bpm, scan):
        return ""
    start = f"The scan says {t['bpm']}, the deck says {bpm:.1f}. "
    if near(bpm * 2, scan):
        return start + "If it feels twice as fast as this, press Double. Then press Save BPM."
    if near(bpm / 2, scan):
        return start + "If it feels half as fast as this, press Half. Then press Save BPM."
    if near(bpm * 1.35, scan) or near(bpm / 1.35, scan):
        return start + "Check the turntable is on the right speed, 33 or 45."
    return start + "If the deck sounds right, press Save BPM."


# ------------------------------------------------------------------ what the helper hears
class DeckReading(BaseModel):
    db: float
    bpm: float | None = Field(None, gt=20, lt=400)
    sure: float = 0


class Reading(BaseModel):
    t: float
    decks: list[DeckReading] = Field(min_length=2, max_length=2)
    offset: float | None = None      # ms, + means deck 2 is behind
    diff: float | None = None        # %, + means deck 2 is fast
    moving: bool = False


class Post(BaseModel):
    helper: str = Field(max_length=64)
    status: str | None = Field(None, max_length=300)
    readings: list[Reading] = Field([], max_length=30)
    lifts: list[int] = Field(min_length=2, max_length=2)
    found: list[dict | None] = Field(min_length=2, max_length=2)
    learned: list[int] = Field(min_length=2, max_length=2)


def put(r, i, ref, note=""):
    """Put a track on a deck. What the deck is measuring goes on; 'reset' stays as you left it."""
    d = r.decks[i]
    d.update(track=ref, cued=None, times=1.0, saved=None, tried=False, note=note, pick=[], unknown=None, learned=0)
    if ref:
        d["wrong"] = None
    r.changed()


def heard(r, i, f):
    """News about a deck nobody has named yet: remembered, or Shazam's answer."""
    from .main import track_info, tracks
    d = r.decks[i]
    if f == r.found[i]:
        return
    r.found[i] = f
    if d["track"] or d["cued"]:
        return
    d.update(pick=[], unknown=None, note="")
    r.changed()
    if not f:
        return
    known, z = f.get("known"), f.get("shazam")
    if known:
        ref = (int(known[0]), str(known[1]))
        if ref != d["wrong"] and track_info(*ref)[1]:
            put(r, i, ref, "Recognized it.")
    elif f.get("asking"):
        d["note"] = "Asking Shazam."
    elif f.get("busy"):
        d["note"] = "Shazam isn't answering, so I'll wait 5 minutes. Pick it below and I'll remember it."
    elif not z:
        d["note"] = "Shazam doesn't know this one. Pick it below and I'll remember it."
    else:
        title, artist = str(z.get("title"))[:200], str(z.get("artist"))[:200]
        d["pick"] = in_library(tracks(r.uid, "collection", "", 10 ** 9)["tracks"], title, artist)
        d["note"] = f"Shazam hears {title} by {artist}. " + ("Is this it?" if d["pick"] else
                    "That isn't in your collection. If you're playing an edit that samples it, pick the edit below and I'll remember it.")
        if not d["pick"]:
            d["unknown"] = " ".join(re.sub(r"[(\[].*?[)\]]", " ", f"{artist} {title}").split())


def measure(r, i, m):
    """Follow a deck's BPM. It counts as steady after 5.6 seconds within 0.6 BPM."""
    d, h = r.decks[i], r.hist[i]
    x = m.decks[i]
    live = x.db > -56
    if x.bpm and x.sure > 0.2:
        h.append((m.t, x.bpm))
    else:
        h.clear()
    r.hist[i] = h = [p for p in h if 0 <= m.t - p[0] < 8]
    v = sorted(p[1] for p in h)
    steady = round(v[len(v) // 2], 2) if len(v) >= 28 and v[-1] - v[0] < 0.6 else None
    if (steady is None) != (d["steady"] is None) or (steady and abs(steady - d["steady"]) >= 0.05) or live != d["live"]:
        d.update(steady=steady, live=live)
        r.changed()
    if steady and (d["speed"] is None or abs(steady - d["speed"]) >= 0.15):     # kept through a breakdown, until the needle lifts
        d["speed"] = steady
        r.changed()


@router.post("/api/users/{uid}/decks/readings")
def readings(uid: int, body: Post):
    r = room(uid)
    now = time.time()
    with r.lock:
        if r.helper != body.helper:
            if r.on():
                raise HTTPException(409, "Another helper is already sending for this person.")
            r.helper, r.lifts = body.helper, None        # a fresh helper counts lifts from zero
            r.found = [None, None]
            r.hist = [[], []]
            r.take.clear()
            r.changed()
        elif not r.on():
            r.changed()
        r.helper_at = now
        if body.status != r.status:
            r.status = body.status
            r.changed()
        if now - r.watched_at > FORGET_RESET and any(d["reset"] for d in r.decks):
            for d in r.decks:
                d["reset"] = False
            r.changed()
        for i, n in enumerate(body.lifts):
            if r.lifts and n != r.lifts[i]:              # the needle came up, or the gap before the next track
                d = r.decks[i]
                last, cued = d["track"] or d["last"], d["cued"]
                put(r, i, cued)
                d.update(last=None if cued else last, wrong=None, speed=None, steady=None)
                r.hist[i], r.found[i] = [], None
        r.lifts = list(body.lifts)
        for m in body.readings:
            r.seq += 1
            r.readings.append((r.seq, m.model_dump()))
            if m.offset is not None:
                r.take.append((m.t, m.offset))
            for i in (0, 1):
                measure(r, i, m)
        for i in (0, 1):
            heard(r, i, body.found[i])
            d = r.decks[i]
            if d["track"] and body.learned[i] != d["learned"]:
                d["learned"] = body.learned[i]
                r.changed()
        ready = [i for i, d in enumerate(r.decks) if r.prefs["auto"] and r.active() and d["track"] and d["reset"] and d["steady"] and not d["tried"]]
        for i in ready:
            t = describe(r.decks[i]["track"])
            if (t["bpm"] and t["bpm_ok"]) or disagree(t, r.decks[i]["steady"] * r.decks[i]["times"]):
                continue
            save(r, i)
        return {"active": r.active(), "shazam": r.prefs["shazam"],
                "decks": [{"key": list(d["track"]), "reset": d["reset"]} if d["track"] else None for d in r.decks]}


def save(r, i):
    """Save the deck's BPM as measured on a turntable. Call with the room locked."""
    from .main import MetaEdit, edit_meta
    d = r.decks[i]
    d["tried"] = True
    if not d["track"] or not d["steady"] or not d["reset"]:
        raise HTTPException(409, "Needs a track, a steady beat, and reset on.")
    rid, pos = d["track"]
    had = describe(d["track"])
    last = lambda: (db.q1("SELECT MAX(id) m FROM meta_log WHERE release_id=? AND position=?", (rid, pos)) or {"m": None})["m"]
    before = last()
    value = f"{round(d['steady'] * d['times'], 1):g}"
    edit_meta(r.uid, rid, pos, MetaEdit(bpm=value, deck=True))
    after = last()
    d["saved"] = after if after != before else None
    d["note"] = f"Saved {value} BPM." + (f" The scan had {had['bpm']}." if had["bpm"] and not had["bpm_ok"] else "")
    r.changed()


# ------------------------------------------------------------------ what a page can do
class Act(BaseModel):
    do: str
    deck: int = Field(0, ge=0, le=1)
    release_id: int | None = None
    position: str | None = Field(None, max_length=40)
    value: float | bool | None = None


@router.post("/api/users/{uid}/decks/do")
def act(uid: int, body: Act):
    from .main import track_info, undo_meta
    r = room(uid)
    with r.lock:
        d, do = r.decks[body.deck], body.do
        if do in ("load", "cue"):
            ref = (body.release_id, body.position)
            if body.release_id is None or not track_info(*ref)[1]:
                raise HTTPException(404, "Can't find that track.")
            if do == "cue" and d["live"]:            # something is still playing there: it goes on when the needle comes up
                d.update(cued=ref)
                r.changed()
            else:
                put(r, body.deck, ref)
        elif do == "clear":
            wrong = d["track"]
            put(r, body.deck, None)
            d.update(last=wrong, wrong=wrong)
        elif do == "uncue":
            d["cued"] = None
        elif do == "reset":
            d["reset"], d["steady"], d["tried"] = bool(body.value), None, False
            r.hist[body.deck] = []
        elif do == "times":
            d["times"] = min(4.0, max(0.25, d["times"] * (2 if body.value and body.value > 1 else 0.5)))
        elif do == "save":
            save(r, body.deck)
        elif do == "undo":
            if d["saved"]:
                undo_meta(d["saved"])
                d.update(saved=None, note="Undone.")
        elif do in ("auto", "shazam", "octave", "fits", "range"):
            r.prefs[do] = float(body.value or 8) if do == "range" else bool(body.value)
            if do == "range":
                r.prefs["range"] = min(50.0, max(1.0, r.prefs["range"]))
            db.x("INSERT OR REPLACE INTO user_prefs(user_id, key, value) VALUES (?, 'decks', ?)", (uid, json.dumps(r.prefs)))
        elif do == "fresh":
            r.take.clear()
        else:
            raise HTTPException(400, "Don't know how to do that.")
        r.changed()
    return view(r)


@router.get("/api/users/{uid}/decks")
def state(uid: int):
    return view(room(uid))


@router.get("/api/users/{uid}/decks/take")
def take(uid: int):
    r = room(uid)
    with r.lock:
        return list(r.take)


@router.get("/api/users/{uid}/decks/events")
async def events(uid: int, request: Request):
    r = await run_in_threadpool(room, uid)

    async def stream():
        shown, seq, quiet = None, r.seq, 0.0
        while not await request.is_disconnected():
            r.watched_at = time.time()
            now = (r.version, r.on())
            if now != shown:
                shown, quiet = now, 0.0
                yield f"event: state\ndata: {json.dumps(await run_in_threadpool(view, r))}\n\n"
            with r.lock:
                new = [m for n, m in r.readings if n > seq]
                seq = r.seq
            if new:
                quiet = 0.0
                yield f"event: readings\ndata: {json.dumps(new)}\n\n"
            quiet += TICK
            if quiet > 5:
                quiet = 0.0
                yield ": still here\n\n"
            await asyncio.sleep(TICK)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/decks/record_hole_decks.py", include_in_schema=False)
def helper_file():
    return FileResponse(HELPER, media_type="text/x-python", filename="record_hole_decks.py", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ what goes with it
def target(d, t):
    """The tempo to match: what's playing now if the deck has settled, else the BPM on file. Returns (bpm, 'deck'|'file', semitones the
    pitch has moved the key)."""
    filed = attention.number(t["bpm"]) if t else None
    if not d["speed"]:
        return filed, "file", 0.0
    bpm = d["speed"] * d["times"]
    if filed:
        bpm = min((bpm * k for k in (0.5, 1, 2)), key=lambda b: abs(math.log(b / filed)))      # count beats the way the record is filed
    ratio = bpm / filed if filed else 1
    moved = 12 * math.log2(ratio) if not d["reset"] and 0.8 < ratio < 1.25 else 0.0
    return bpm, "deck", moved


def matches(rows, bpm, moved=0.0, reach=8.0, octave=False, skip=None):
    """Your tracks that can be pitched to this tempo: confirmed BPMs first, then scanned ones, then doubtful ones; closest first."""
    doubts = {(c["release_id"], c["position"]): c for c in attention.find(rows)["check"]}
    out = []
    for t in rows:
        filed = attention.number(t["bpm"])
        if not filed or t["release_id"] == skip or not t["position"]:
            continue
        doubt = doubts.get((t["release_id"], t["position"]))
        tries = [(filed, 1)]
        if octave:
            tries += [(filed * 2, 2), (filed / 2, 0.5)]
        fix = attention.number(doubt["suggest"]) if doubt else None
        if fix:
            tries.append((fix, 1))
        b, times = min(tries, key=lambda x: abs(bpm / x[0] - 1))
        pct = (bpm / b - 1) * 100
        if abs(pct) > reach + 1e-6:
            continue
        # Pitching a record moves its key too: about a semitone for every 6%. Compare the keys as they'll sound.
        shift = 12 * math.log2(1 + pct / 100) - moved
        out.append({**{k: t.get(k) for k in ("release_id", "position", "title", "artist", "record", "record_artist", "label", "catno", "year",
                                             "thumb", "bpm", "key", "duration")},
                    "bpm_ok": bool(t["bpm_ok"]), "pct": round(pct, 1) + 0.0, "times": times, "tier": 2 if doubt else 0 if t["bpm_ok"] else 1,
                    "shift": round(shift), "bend": round(shift - round(shift), 2),        # bend: how far between keys it lands
                    "why": doubt["why"] if doubt else None, "suggest": doubt["suggest"] if doubt else None})
    out.sort(key=lambda t: (t["tier"], abs(t["pct"]), (t["artist"] or "").lower()))
    return out


@router.get("/api/users/{uid}/decks/match")
def match(uid: int, deck: int = 0):
    """What you own that goes with the record on this deck."""
    from .main import tracks
    r = room(uid)
    with r.lock:
        d = dict(r.decks[1 if deck else 0])
        prefs = dict(r.prefs)
    t = describe(d["track"])
    bpm, source, moved = target(d, t)
    head = {"deck": 1 if deck else 0, "bpm": round(bpm, 1) if bpm else None, "from": source, "key": t["key"] if t else None,
            "semitones": round(moved), "range": prefs["range"]}
    if not bpm:
        return {**head, "tracks": []}
    rows = tracks(uid, "collection", "", 10 ** 9)["tracks"]
    return {**head, "tracks": matches(rows, bpm, moved, prefs["range"], prefs["octave"], d["track"][0] if d["track"] else None)}
