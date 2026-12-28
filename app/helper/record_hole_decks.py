# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["numpy", "sounddevice", "shazamio==0.9.0"]
# ///
"""Record Hole deck helper: listens to two turntables through a DJM-450 and tells Record Hole what it hears.

  uv run record_hole_decks.py --record-hole http://ADDRESS:8077      remembers the address for next time
  uv run record_hole_decks.py                                       after that
  uv run record_hole_decks.py --wav recording.wav                   use a saved recording in place of the mixer

Everything you see is on the Decks tab in Record Hole. This only makes outgoing calls to Record Hole (tempo and beat
readings, never audio) and, if you allow it there, asks Shazam about records it doesn't know (a fingerprint, not audio).
Records it has learned stay on this computer in ~/.beatmatch_trainer/records, shared with the older trainer.
"""
import argparse
import asyncio
import http.client
import io
import json
import os
import queue
import shutil
import sys
import threading
import time
import urllib.parse
import uuid
import wave

import numpy as np

# ------------------------------------------------------------------ tempo and beat position
HOP, WIN, RATE = 96, 1024, 48000
FPS = RATE / HOP                       # 500 onset frames per second
KEEP = int(8 * FPS)
BINS = 96
BANDS = ((1, 4), (5, 43), (107, 256))  # FFT bins: kick, middle, hi-hats
WEIGHT = np.array([1.0, 1.0, 0.7])
LOW, HIGH = 75.0, 180.0
HARM = (1, 2, 4)
FAST = 0.5                             # seconds; smaller reacts sooner but is jumpier

_age = np.arange(KEEP)[::-1] / FPS     # seconds before now, oldest first
_x = np.linspace(0, 1, KEEP)
_w = (np.where(_x < 0.7, np.sin(np.pi * _x / 1.4), np.cos(np.pi * (_x - 0.7) / 0.6)) ** 2).astype(np.float32)
_grid = np.arange(LOW, HIGH, 0.25)
_coarse = np.exp(2j * np.pi * np.concatenate([_grid * k for k in HARM])[:, None] / 60 * _age[None]).astype(np.complex64)
_hann = np.hanning(WIN).astype(np.float32)


class Deck:
    def __init__(self):
        self.buf = np.zeros(WIN - HOP, np.float32)
        self.prev = None
        self.ceil = np.full(3, 1e-7)
        self.flux = np.zeros((KEEP, 3), np.float32)
        self.level = 0.0
        self.bpm = None
        self.beat_age = None
        self.sure = 0.0

    def feed(self, stereo):
        """Add 48 kHz stereo audio. Length must be a multiple of HOP."""
        x = stereo.mean(axis=1).astype(np.float32)
        self.level = float(np.sqrt(np.mean(x * x)))
        joined = np.concatenate([self.buf, x])
        self.buf = joined[-(WIN - HOP):]
        frames = np.lib.stride_tricks.sliding_window_view(joined, WIN)[::HOP]
        p = np.abs(np.fft.rfft(frames * _hann, axis=1)) ** 2
        e = np.stack([p[:, a:b + 1].sum(axis=1) for a, b in BANDS], axis=1)
        self.ceil = np.maximum(self.ceil * 0.995, e.max(axis=0) + 1e-7)
        e = np.log(e + 0.003 * self.ceil)
        if self.prev is None:
            self.prev = np.repeat(e[:1], 3, axis=0)
        run = np.vstack([self.prev, e])
        self.prev = run[-3:]
        f = np.maximum(run[3:] - run[:-3], 0)
        self.flux = np.vstack([self.flux[len(f):], f.astype(np.float32)])

    def estimate(self, near=None):
        """Update bpm, beat_age (seconds since the last beat) and sure (0 to 1)."""
        if self.level < 0.0015 or not self.flux[:KEEP // 2].any():
            self.bpm = self.beat_age = None
            self.sure = 0.0
            return
        z = self.flux - self.flux.mean(axis=0)
        z = z / (z.std(axis=0) + 1e-6) * _w[:, None]
        norm = np.sqrt((z ** 2).sum(axis=0) * KEEP) + 1e-9
        s = (np.abs(_coarse @ z) / norm @ WEIGHT).reshape(3, -1).sum(axis=0)
        bias = np.exp(-0.5 * (np.log2(_grid / 122) / 0.7) ** 2)
        if near:
            bias = bias * (1 + 0.3 * (np.abs(_grid / near - 1) < 0.1))
        if self.bpm:
            bias = bias * (1 + 0.25 * (np.abs(_grid / self.bpm - 1) < 0.03))
        j = int(np.argmax(s * bias))
        fine = np.arange(_grid[j] - 0.4, _grid[j] + 0.4, 0.02)
        m = np.exp(2j * np.pi * np.concatenate([fine * k for k in HARM])[:, None] / 60 * _age[None]).astype(np.complex64)
        q = (np.abs(m @ z) / norm @ WEIGHT).reshape(3, -1).sum(axis=0)
        k = int(np.argmax(q))
        bpm = fine[k]
        if 0 < k < len(q) - 1:
            d = q[k - 1] - 2 * q[k] + q[k + 1]
            if d < 0:
                bpm += 0.02 * 0.5 * (q[k - 1] - q[k + 1]) / d
        self.sure = float(np.clip((q[k] / (np.median(s) + 1e-9) - 2) / 4, 0, 1))

        # Fold recent onsets onto one beat and look for the strongest spot.
        self.bpm = float(bpm)
        # A slow view decides which spot is the beat; a fast view follows the hand.
        n = int(5 * FPS)
        age, on = _age[-n:], self.flux[-n:] / (self.flux[-n:].mean(axis=0) + 1e-6)
        where = ((age * bpm / 60) % 1 * BINS).astype(int) % BINS
        slow, prof = (self.fold(where, on @ WEIGHT, np.exp(-age / tau)) for tau in (1.6, FAST))
        near_old = int(np.argmax(slow))
        if self.predicted is not None:
            c = int(self.predicted * BINS) % BINS
            around = [(c + r) % BINS for r in range(-13, 14)]
            if slow[around].max() > 0.6 * slow.max():
                near_old = c
        around = [(near_old + r) % BINS for r in range(-13, 14)]
        peak = max(around, key=lambda k: prof[k])
        idx = np.arange(-4, 5)
        v = np.maximum(prof[(peak + idx) % BINS] - prof.mean(), 0)
        at = (peak + 0.5 + (idx * v).sum() / (v.sum() + 1e-9)) / BINS
        self.beat_age = float(at % 1 * 60 / bpm)
        self.predicted = at % 1

    predicted = None

    @staticmethod
    def fold(where, onset, w):
        hist = np.bincount(where, onset * w, minlength=BINS) / (np.bincount(where, w, minlength=BINS) + 1e-3 * w.sum() / BINS)
        return sum(np.roll(hist, r) * v for r, v in ((-2, 1), (-1, 2), (0, 3), (1, 2), (2, 1))) / 9

    def advance(self, seconds):
        """Move the expected beat position forward between estimates."""
        if self.predicted is not None and self.bpm:
            self.predicted = (self.predicted + seconds * self.bpm / 60) % 1


class Pair:
    STEP = 0.2

    def __init__(self):
        self.decks = [Deck(), Deck()]
        self.time = 0.0
        self.gaps = []                 # (time, unwrapped gap in ms)

    def feed(self, block):
        """block: 0.2 s of 4-channel audio (deck 1 left/right, deck 2 left/right)."""
        self.time += len(block) / RATE
        for i, d in enumerate(self.decks):
            d.feed(block[:, 2 * i:2 * i + 2])
            d.advance(len(block) / RATE)
        a, b = self.decks
        a.estimate(b.bpm if b.sure > a.sure else None)
        b.estimate(a.bpm)
        out = {"t": round(self.time, 2), "decks": [
            {"db": round(20 * np.log10(d.level + 1e-6), 1), "bpm": d.bpm and round(d.bpm, 2),
             "sure": round(d.sure, 2)} for d in self.decks], "offset": None, "diff": None, "moving": False}
        if a.bpm and b.bpm and min(a.sure, b.sure) > 0.12 and abs(b.bpm / a.bpm - 1) < 0.12:
            beat = 60 / a.bpm
            gap = (a.beat_age - b.beat_age + beat / 2) % beat - beat / 2
            out["offset"] = round(gap * 1000, 1)          # + means deck 2 is behind
            # Speed difference comes from how fast the gap is changing, which
            # settles a few seconds after a nudge. + means deck 2 is fast.
            ms, g = beat * 1000, gap * 1000
            if self.gaps and self.time - self.gaps[-1][0] < 1.1:
                g += round((self.gaps[-1][1] - g) / ms) * ms
            else:
                self.gaps = []
            self.gaps = [p for p in self.gaps if self.time - p[0] < 6] + [(self.time, g)]
            out["moving"] = True
            # Use the longest recent stretch that is a straight line: short just
            # after a nudge, longer (and steadier) once you leave it alone.
            for count in (30, 24, 18, 13, 9):
                if len(self.gaps) >= count:
                    t, y = np.array(self.gaps[-count:]).T
                    fit = np.polyfit(t - t[-1], y, 1)
                    if np.abs(np.polyval(fit, t - t[-1]) - y).max() < 6:
                        out["diff"], out["moving"] = round(-fit[0] / 10, 3), False
                        break
        return out


# ------------------------------------------------------------------ remembering records
ID_RATE = 12000
ID_HOP, ID_WIN = 512, 2048
_ihann = np.hanning(ID_WIN).astype(np.float32)
_k = np.arange(97) - 48
_lp = (np.sinc(_k * 0.21) * np.hamming(97)).astype(np.float32)
_lp /= _lp.sum()


def shrink(x):
    """48 kHz mono to 12 kHz."""
    return np.convolve(x, _lp, "same")[::4].astype(np.float32)


def _rolling_max(a, r, axis):
    pad = [(0, 0), (0, 0)]
    pad[axis] = (r, r)
    b = np.pad(a, pad, constant_values=-99)
    return np.lib.stride_tricks.sliding_window_view(b, 2 * r + 1, axis=axis).max(axis=-1)


def prints(x):
    """Pairs of loud spots in the spectrum: (hash, frame) arrays."""
    empty = np.zeros(0, np.uint32), np.zeros(0, np.int32)
    if len(x) < ID_WIN * 4:
        return empty
    f = np.lib.stride_tricks.sliding_window_view(x, ID_WIN)[::ID_HOP]
    s = np.log(np.abs(np.fft.rfft(f * _ihann, axis=1))[:, 20:680] + 1e-4).astype(np.float32)
    s = s - np.convolve(s.mean(axis=0), np.ones(31) / 31, "same")[None]
    top = _rolling_max(_rolling_max(s, 10, 1), 4, 0)
    t, q = np.nonzero((s == top) & (s > s.mean() + 0.5 * s.std()))
    keep, power = [], s[t, q]
    for block in range(0, len(s), 23):                 # about 30 spots a second
        i = np.nonzero((t >= block) & (t < block + 23))[0]
        keep.append(i[np.argsort(-power[i])[:30]])
    keep = np.sort(np.concatenate(keep))
    t, q = t[keep], q[keep]
    hs, ts = [], []
    for ahead in range(1, 14):
        dt, dq = t[ahead:] - t[:-ahead], q[ahead:] - q[:-ahead]
        ok = (dt >= 2) & (dt < 34) & (np.abs(dq) < 126)
        a = q[:-ahead][ok]
        hs.append((a // 2).astype(np.uint32) << 13 | ((dq[ok] + 126) // 2).astype(np.uint32) << 6 | dt[ok].astype(np.uint32))
        ts.append(t[:-ahead][ok])
    return np.concatenate(hs), np.concatenate(ts).astype(np.int32)


class Memory:
    def __init__(self, folder):
        self.folder, self.tracks, self.parts, self.index = folder, [], {}, None
        os.makedirs(folder, exist_ok=True)
        for name in sorted(os.listdir(folder)):
            if name.endswith(".npz") and not name.endswith(".tmp.npz"):
                try:
                    d = np.load(os.path.join(folder, name))
                    key = tuple(json.loads(str(d["key"])))
                    self.parts[key] = [d["h"], d["t"]]
                except (OSError, ValueError, KeyError):
                    print(f"Skipped a damaged file: {name}")

    def add(self, key, x):
        """Learn more of a track. Each stretch gets its own place on the time line."""
        h, t = prints(x)
        old = self.parts.get(key)
        if old:
            start = int(old[1].max(initial=0)) + 400
            h, t = np.concatenate([old[0], h]), np.concatenate([old[1], t + start])
        self.parts[key] = [h, t]
        self.index = None

    def seconds(self, key):
        p = self.parts.get(key)
        return 0 if p is None else len(np.unique(p[1] // 23))

    def save(self, key):
        h, t = self.parts[key]
        safe = "".join(c if c.isalnum() else "-" for c in f"{key[0]}_{key[1]}") + f"_{abs(hash_text(key[1]))}"
        path = os.path.join(self.folder, safe)
        np.savez_compressed(f"{path}.{os.getpid()}.tmp.npz", h=h, t=t, key=json.dumps(list(key)))
        os.replace(f"{path}.{os.getpid()}.tmp.npz", path + ".npz")

    def _build(self):
        self.tracks = list(self.parts)
        if not self.tracks:
            return
        h = np.concatenate([self.parts[k][0] for k in self.tracks])
        t = np.concatenate([self.parts[k][1] for k in self.tracks])
        w = np.concatenate([np.full(len(self.parts[k][0]), i, np.int32) for i, k in enumerate(self.tracks)])
        o = np.argsort(h, kind="stable")
        self.index = h[o], t[o], w[o]

    def scores(self, x):
        """Best votes per track over a range of pitches: {key: (votes, pitch %)}."""
        if self.index is None:
            self._build()
        best = {}
        if self.index is None:
            return best
        H, T, W = self.index
        for pitch in PITCHES:
            r = 1 / (1 + pitch / 100)                  # undo the pitch before comparing
            y = x if pitch == 0 else np.interp(np.arange(0, len(x) - 1, r), np.arange(len(x)), x).astype(np.float32)
            h, t = prints(y)
            a, b = np.searchsorted(H, h, "left"), np.searchsorted(H, h, "right")
            n = np.minimum(b - a, 60)
            if not n.sum():
                continue
            i = np.repeat(a, n) + (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n))
            lag = T[i] - np.repeat(t, n)
            code = W[i].astype(np.int64) * (1 << 24) + (lag + (1 << 20)) // 2
            u, c = np.unique(code, return_counts=True)
            near = np.where(np.r_[np.diff(u) == 1, False], np.r_[c[1:], 0], 0)
            v = c + near
            for w in np.unique(u >> 24):
                m = int(v[(u >> 24) == w].max())
                k = self.tracks[int(w)]
                if m > best.get(k, (0, 0))[0]:
                    best[k] = (m, pitch)
        return best

    def match(self, x):
        s = sorted(self.scores(x).items(), key=lambda kv: -kv[1][0])
        if not s:
            return None
        (key, (votes, pitch)), rest = s[0], (s[1][1][0] if len(s) > 1 else 0)
        return (key, pitch) if votes >= MIN_VOTES and votes >= 2 * rest else None


PITCHES = [0] + [s * p / 2 for p in range(1, 17) for s in (1, -1)]
MIN_VOTES = 14


def hash_text(s):
    return sum(ord(c) * 31 ** i for i, c in enumerate(s)) % 99991


# ------------------------------------------------------------------ working out what's playing
class Listener(threading.Thread):
    """Works out what's playing: first from records it remembers, then from Shazam."""
    QUIET, SPAN = 0.003, 12               # about -50 dB; seconds of audio per look

    def __init__(self, folder):
        super().__init__(daemon=True)
        self.memory, self.lock = Memory(folder), threading.Lock()
        self.page = {"active": False, "shazam": False, "decks": [None, None]}
        self.decks = [self.blank() for _ in range(2)]
        self.lifts, self.found = [0, 0], [None, None]
        self.next_shazam, self.blocked = 0.0, 0.0

    @staticmethod
    def blank():
        return {"audio": [], "sound": 0.0, "quiet": 0.0, "heard": False, "look": 8.0, "ask": [12.0, 45.0], "learn": []}

    def hear(self, block):
        """Called with every 0.2 s of four-channel audio."""
        with self.lock:
            for i, d in enumerate(self.decks):
                x = block[:, 2 * i:2 * i + 2].mean(axis=1).astype(np.float32)
                step = len(x) / 48000
                if np.sqrt(np.mean(x * x)) < self.QUIET:
                    d["quiet"] += step
                    if d["heard"] and d["quiet"] >= 1.2:   # needle lifted, or the gap before the next track
                        self.decks[i] = self.blank()
                        self.lifts[i] += 1
                        self.found[i] = None
                        self.page["decks"][i] = None
                    continue
                d["quiet"] = 0.0
                d["sound"] += step
                d["heard"] = d["heard"] or d["sound"] > 2
                d["audio"] = (d["audio"] + [x])[-int(self.SPAN / step):]
                now = self.page["decks"][i]
                if self.page["active"] and now and now["reset"]:
                    d["learn"].append(x)

    def set_page(self, page):
        with self.lock:
            old = self.page["decks"]
            self.page = page
            for i, new in enumerate(page["decks"]):
                if new != old[i]:
                    self.decks[i]["learn"] = []
                if new:
                    self.found[i] = None

    def status(self):
        with self.lock:
            decks = self.page["decks"]
            return {"lifts": list(self.lifts), "found": list(self.found),
                    "learned": [self.memory.seconds(tuple(d["key"])) if d else 0 for d in decks]}

    def run(self):
        while True:
            time.sleep(0.4)
            for i in (0, 1):
                try:
                    self.work(i)
                except Exception as e:  # keep listening whatever one clip does
                    print(f"Couldn't work on deck {i + 1}: {type(e).__name__}: {e}")

    def work(self, i):
        with self.lock:
            d, page = self.decks[i], self.page
            now = page["decks"][i]
            lift = self.lifts[i]
            if not page["active"]:
                return
            chunk = None
            if now and len(d["learn"]) >= 50:              # ten seconds of a confirmed track
                chunk, d["learn"] = np.concatenate(d["learn"]), d["learn"][-8:]
            look = not now and d["sound"] >= d["look"]
            if look:
                d["look"] = d["sound"] + 4
            clip = np.concatenate(d["audio"]) if look else None
            ask = look and page["shazam"] and d["ask"] and d["sound"] >= d["ask"][0]
        if chunk is not None:
            key = tuple(now["key"])
            small = shrink(chunk)
            known = self.memory.match(small)
            if known is None and self.memory.seconds(key) < 900:
                self.memory.add(key, small)
                self.memory.save(key)
        if clip is None:
            return
        hit = self.memory.match(shrink(clip))
        if hit:
            return self.tell(i, lift, {"known": list(hit[0]), "pitch": hit[1]})
        if ask and time.time() >= max(self.next_shazam, self.blocked):
            with self.lock:
                d["ask"].pop(0)
            self.next_shazam = time.time() + 15
            self.tell(i, lift, {"asking": True})
            try:
                self.tell(i, lift, {"shazam": shazam(clip)})
            except Exception:
                self.blocked = time.time() + 300
                self.tell(i, lift, {"busy": True})

    def tell(self, i, lift, news):
        with self.lock:
            if self.lifts[i] == lift and not self.page["decks"][i]:
                self.found[i] = news


def shazam(clip):
    """Ask Shazam once. Sends a fingerprint, not the audio. Returns title and artist, or None."""
    from aiohttp_retry import ExponentialRetry
    from shazamio import Shazam
    from shazamio.client import HTTPClient
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes((clip / (np.abs(clip).max() + 1e-6) * 26000).astype("<i2").tobytes())

    async def go():
        async with HTTPClient(retry_options=ExponentialRetry(attempts=1)) as client:
            return await asyncio.wait_for(Shazam(http_client=client).recognize(out.getvalue()), 15)

    got = asyncio.run(go())
    if "matches" not in got and "track" not in got:
        raise ValueError("no answer")
    t = got.get("track")
    return {"title": t["title"], "artist": t["subtitle"]} if t else None


# ------------------------------------------------------------------ talking to Record Hole
class Sender(threading.Thread):
    """Posts readings in the background, so a slow network never holds up the listening."""

    def __init__(self, base, user, listener):
        super().__init__(daemon=True)
        u = urllib.parse.urlsplit(base)
        self.where, self.prefix, self.https = u.netloc, u.path.rstrip("/"), u.scheme == "https"
        self.base, self.user, self.listener = base, user, listener
        self.id, self.lock, self.wake = uuid.uuid4().hex, threading.Lock(), threading.Event()
        self.waiting, self.status, self.active, self.uid, self.said = [], "Starting", False, None, None
        self.conn = None

    def say(self, text):
        if text != self.said:
            self.said = text
            print(time.strftime("%H:%M  ") + text, flush=True)

    def reading(self, r):
        with self.lock:
            self.status = None
            self.waiting = (self.waiting + [r])[-15:]      # after a hiccup, old readings are no use
        self.wake.set()

    def problem(self, text):
        with self.lock:
            self.status, self.waiting = text, []
        self.wake.set()
        self.say(text)

    def call(self, method, path, body=None):
        if self.conn is None:
            self.conn = (http.client.HTTPSConnection if self.https else http.client.HTTPConnection)(self.where, timeout=6)
        try:
            self.conn.request(method, self.prefix + "/api" + path, None if body is None else json.dumps(body),
                              {"Content-Type": "application/json"} if body is not None else {})
            res = self.conn.getresponse()
            return res.status, json.loads(res.read() or b"null")
        except (OSError, http.client.HTTPException, ValueError):
            self.conn.close()
            self.conn = None
            raise

    def who(self):
        code, people = self.call("GET", "/users")
        if code != 200 or not isinstance(people, list):
            raise ValueError
        if not people:
            self.say("Record Hole has nobody set up yet. Add yourself there first.")
            return None
        mine = [p for p in people if p["name"].lower() == self.user.lower()] if self.user else people
        if len(mine) != 1:
            names = ", ".join(p["name"] for p in people)
            self.say(f"Whose decks are these? Start again with --user and one of these names: {names}")
            return None
        self.say(f"Connected to Record Hole as {mine[0]['name']}. Open the Decks tab there.")
        return mine[0]["id"]

    def run(self):
        while True:
            self.wake.wait(1)
            self.wake.clear()
            try:
                if self.uid is None:
                    self.uid = self.who()
                    if self.uid is None:
                        time.sleep(5)
                        continue
                with self.lock:
                    send, self.waiting, status = self.waiting, [], self.status
                code, page = self.call("POST", f"/users/{self.uid}/decks/readings",
                                       {"helper": self.id, "status": status, "readings": send, **self.listener.status()})
                if code == 200:
                    self.listener.set_page({"active": page["active"], "shazam": page["shazam"], "decks": page["decks"]})
                    if self.said and self.said.startswith("Can't reach"):
                        self.say("Connected again.")
                    if not page["active"]:
                        time.sleep(0.8)                    # nobody has the Decks tab open: check in now and then
                elif code == 409:
                    self.say("Another helper is already sending for this person. Waiting for it to stop.")
                    time.sleep(3)
                elif code == 404:
                    self.uid = None
                    self.say("This Record Hole doesn't have the Decks tab yet. Update it, then this will connect.")
                    time.sleep(10)
                else:
                    self.say(f"Record Hole said {code}. Trying again.")
                    time.sleep(3)
            except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
                self.listener.set_page({"active": False, "shazam": False, "decks": [None, None]})
                self.say(f"Can't reach Record Hole at {self.base}. Trying again.")
                time.sleep(2)


# ------------------------------------------------------------------ listening
def from_wav(path, sender, listener, loop):
    """Play a saved recording through the helper in real time."""
    with wave.open(path, "rb") as w:
        if w.getframerate() != RATE or w.getsampwidth() != 2 or w.getnchannels() < 4:
            sys.exit("That recording isn't a 48 kHz, 16-bit file with both decks in it.")
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())[:, :4] / 32768
    pair, n, start, count = Pair(), RATE // 5, time.monotonic(), 0
    while True:
        for i in range(len(x) // n):
            block = x[i * n:(i + 1) * n]
            listener.hear(block)
            sender.reading(pair.feed(block))
            count += 1
            time.sleep(max(0, start + count * 0.2 - time.monotonic()))
        if not loop:
            break
    print("End of the recording. Press Ctrl-C to quit.")
    while True:
        time.sleep(1)


def from_mixer(sender, listener):
    import sounddevice as sd
    n = RATE // 5
    while True:
        found = [i for i, d in enumerate(sd.query_devices())
                 if "DJM" in d["name"].upper() and d["max_input_channels"] >= 4]
        if not found:
            sender.problem("Can't find the DJM-450. Check that it's on and the USB cable is in.")
        else:
            q, pair = queue.Queue(), Pair()
            try:
                with sd.InputStream(device=found[0], channels=4, samplerate=RATE, blocksize=n // 4, dtype="float32",
                                    callback=lambda data, frames, t, status: q.put(data.copy())):
                    sender.say("Listening to the mixer. Press Ctrl-C to quit.")
                    parts = []
                    while True:
                        parts.append(q.get(timeout=2))
                        if len(parts) == 4:
                            block = np.concatenate(parts)
                            listener.hear(block)
                            sender.reading(pair.feed(block))
                            parts = []
            except queue.Empty:
                sender.problem("The mixer stopped sending audio. Trying again.")
            except sd.PortAudioError as e:
                sender.problem(f"Couldn't open the mixer. Trying again. ({e})")
        time.sleep(2)
        sd._terminate()  # rescan, so a mixer plugged in later is found
        sd._initialize()


def settings(address, user, path):
    """The address and name given last time, so a plain start works."""
    try:
        with open(path) as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    if address:
        address = address.strip().rstrip("/")
        if "://" not in address:
            address = "http://" + address
        if user is None and address == old.get("record_hole"):
            user = old.get("user")
    else:
        address, user = old.get("record_hole"), user or old.get("user")
    if not address:
        sys.exit("Tell me where Record Hole is the first time:\n  uv run record_hole_decks.py --record-hole http://ADDRESS:8077")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"record_hole": address, "user": user}, f)
    return address, user


def main():
    p = argparse.ArgumentParser(description="Listens to two turntables through a DJM-450 for Record Hole's Decks tab.")
    p.add_argument("--record-hole", help="address of Record Hole, like http://192.168.1.20:8077 (remembered)")
    p.add_argument("--user", help="your name in Record Hole, if more than one person uses it (remembered)")
    p.add_argument("--wav", help="use a saved deck_test recording in place of the mixer")
    p.add_argument("--loop", action="store_true", help="with --wav: keep repeating it")
    p.add_argument("--folder", default="~/.beatmatch_trainer", help="folder for settings and remembered records")
    a = p.parse_args()
    home = os.path.expanduser(a.folder)
    base, user = settings(a.record_hole, a.user, os.path.join(home, "helper.json"))
    records, safe = os.path.join(home, "records"), os.path.join(home, "records-before-decks-tab")
    if os.path.isdir(records) and not os.path.exists(safe):
        shutil.copytree(records, safe)            # what the older trainer learned, kept as it was
    listener = Listener(records)
    listener.start()
    sender = Sender(base, user, listener)
    sender.start()
    try:
        from_wav(a.wav, sender, listener, a.loop) if a.wav else from_mixer(sender, listener)
    except KeyboardInterrupt:
        print("\nBye.")


if __name__ == "__main__":
    main()
