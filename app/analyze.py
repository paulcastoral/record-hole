"""BPM + key from audio, on your own machine (CPU, a few seconds per track).

Sources, in order:
  1. ReccoBeats: BPM and key already worked out from the full track. A lookup, no audio involved.
  2. Apple's public 30-second preview (clean, legit), when the track is on Apple Music.
  3. YouTube (optional fallback): the track's video linked on Discogs, else a YouTube search.
     Vinyl rips can be a little off-speed, so results are labelled with their source and stay
     "unconfirmed" until a person checks them.

Analysis uses Essentia (RhythmExtractor2013 + KeyExtractor with the EDM key profile) when installed,
falling back to a small numpy/scipy implementation.
"""
import difflib
import os
import re
import shutil
import subprocess
import tempfile

import httpx
import numpy as np

SR = 44100

CAMELOT = {  # (tonic, scale) -> Camelot
    ("Ab", "minor"): "1A", ("B", "major"): "1B", ("Eb", "minor"): "2A", ("F#", "major"): "2B",
    ("Bb", "minor"): "3A", ("Db", "major"): "3B", ("F", "minor"): "4A", ("Ab", "major"): "4B",
    ("C", "minor"): "5A", ("Eb", "major"): "5B", ("G", "minor"): "6A", ("Bb", "major"): "6B",
    ("D", "minor"): "7A", ("F", "major"): "7B", ("A", "minor"): "8A", ("C", "major"): "8B",
    ("E", "minor"): "9A", ("G", "major"): "9B", ("B", "minor"): "10A", ("D", "major"): "10B",
    ("F#", "minor"): "11A", ("A", "major"): "11B", ("Db", "minor"): "12A", ("E", "major"): "12B",
}
ENHARMONIC = {"G#": "Ab", "D#": "Eb", "A#": "Bb", "C#": "Db", "Gb": "F#", "Cb": "B", "Fb": "E", "E#": "F", "B#": "C"}
NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


class AnalyzeError(ValueError):
    pass


def camelot(tonic, scale):
    t = ENHARMONIC.get(tonic, tonic)
    return CAMELOT.get((t, scale))


def _norm(s):
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", (s or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _sim(a, b):
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


# Words in brackets that don't make it a different recording.
PLAIN = set("original mix version album single remaster remastered digital stereo mono feat ft featuring with the a an and of "
            "12 7 inch lp explicit bonus track edit radio extended full length long short".split())


# A bracket only names a version if it says so; "(Don't Hurt Me)" is just a subtitle.
MARKS = set("mix remix rmx dub edit edited live instrumental acapella acappella version rework vip demo reprise megamix "
            "take session sessions vocal medley cut beats".split())


def version_words(title):
    """What makes this version its own: 'Love (Kenny Dope Dub)' -> {kenny, dope, dub}. Empty for the plain track."""
    title = (title or "").lower()
    inside = [a or b for a, b in re.findall(r"\(([^)]*)\)|\[([^\]]*)\]", title)] + re.findall(r"\s[-–]\s(.*)$", title)
    words = set()
    for part in inside:
        found = set(re.findall(r"[a-z0-9]+", part))
        if found & MARKS and not re.match(r"\s*(feat|ft|featuring|with)\b", part):
            words |= found
    return {w for w in words if w not in PLAIN and not re.fullmatch(r"(19|20)\d\d", w)}


def same_track(artist, title, hit_artist, hit_title):
    """For unattended scans: the title, the artist and the version all have to agree."""
    base = lambda s: _norm(re.sub(r"\s[-–]\s.*$", "", s or ""))
    a, b = base(title), base(hit_title)
    if not a or not b or difflib.SequenceMatcher(None, a, b).ratio() < 0.88:
        return False
    if _sim(artist, hit_artist) < 0.8:
        return False
    mine, theirs = version_words(title), version_words(hit_title)
    return mine == theirs or bool(mine and theirs and len(mine & theirs) / len(mine | theirs) >= 0.6)


class LookupBusy(AnalyzeError):
    """ReccoBeats or Deezer didn't answer, or asked us to slow down. Not the same as 'no such track'."""

    def __init__(self, msg, wait=None):
        super().__init__(msg)
        self.wait = wait


class AppleBusy(AnalyzeError):
    """Apple asked us to slow down. Not the same as 'no such track'."""


# ------------------------------------------------------------------ fetching audio
def apple_hits(artist, title):
    r = httpx.get("https://itunes.apple.com/search", timeout=12,
                  params={"term": f"{artist} {title}", "media": "music", "entity": "song", "limit": 10})
    if r.status_code in (403, 429) or r.status_code >= 500:
        raise AppleBusy(f"Apple said {r.status_code}")
    return r.json().get("results", [])


def _get_json(who, url, params):
    try:
        r = httpx.get(url, params=params, timeout=12)
    except httpx.HTTPError as e:
        raise LookupBusy(f"Couldn't reach {who}") from e
    if r.status_code == 429 or r.status_code >= 500:
        after = r.headers.get("Retry-After", "")
        raise LookupBusy(f"{who} said {r.status_code}", int(after) if after.isdigit() else None)
    try:
        return r.json() if r.status_code == 200 else {}
    except ValueError as e:
        raise LookupBusy(f"{who} sent something unreadable") from e


def _seconds(d):
    parts = str(d or "").split(":")
    return sum(int(p) * 60 ** i for i, p in enumerate(reversed(parts))) if all(p.isdigit() for p in parts) else 0


def find_recco(artist, title, length=None):
    """Ready-made BPM and key from ReccoBeats, or None. Nothing to download or analyze.
    ReccoBeats only knows recordings by ID (ISRC), so Deezer's free search finds that first. Strict about the version;
    `length` ("7:12", from Discogs) then picks between, say, the 7" and the 12". Raises LookupBusy if either didn't answer."""
    words = " ".join(re.sub(r"[^\w\s']", " ", f"{artist} {title or ''}").split())
    d = _get_json("Deezer", "https://api.deezer.com/search", {"q": words, "limit": 25})
    if d.get("error"):
        raise LookupBusy("Deezer asked for a break")
    want, hits = _seconds(length), {}
    for h in d.get("data") or []:
        if h.get("isrc") and same_track(artist, title, (h.get("artist") or {}).get("name"), h.get("title")):
            hits.setdefault(h["isrc"], h)
    best = sorted(hits.values(), key=lambda h: abs((h.get("duration") or 0) - want) if want else 0)
    if want:       # a very different length is a different edit, whatever it's called
        best = [h for h in best if not h.get("duration") or abs(h["duration"] - want) <= max(45, want * 0.25)]
    best = best[:5]
    if not best:
        return None
    r = _get_json("ReccoBeats", "https://api.reccobeats.com/v1/audio-features", {"ids": ",".join(h["isrc"] for h in best)})
    feats = {}
    for f in r.get("content") or []:
        if (f.get("tempo") or 0) > 30:
            feats.setdefault(f.get("isrc"), f)
    h = next((h for h in best if h["isrc"] in feats), None)
    if not h:
        return None
    f = feats[h["isrc"]]
    tonic = NOTES[f["key"]] if f.get("key") in range(12) else None
    res = tidy({"bpm": float(f["tempo"]), "tonic": tonic, "scale": "major" if f.get("mode") == 1 else "minor",
                "bpm_conf": None, "key_conf": None, "engine": "reccobeats"})
    if not tonic:
        res["key_name"] = None
    return {**res, "source": "recco", "source_title": f'{h["artist"]["name"]} – {h["title"]}', "source_url": h.get("link")}


def find_apple_strict(artist, title):
    """The preview for exactly this track and version, or None. Raises AppleBusy or an httpx error if Apple didn't answer."""
    for h in apple_hits(artist, re.sub(r"[\[\]()]", " ", title or "")):
        if h.get("previewUrl") and same_track(artist, title, h.get("artistName"), h.get("trackName")):
            return {"url": h["previewUrl"], "title": f'{h.get("artistName")} – {h.get("trackName")}', "page": h.get("trackViewUrl")}
    return None


def find_apple(artist, title):
    """Best-matching Apple preview, or None. Matching is strict: a wrong track is worse than none."""
    try:
        hits = apple_hits(artist, title)
    except Exception:
        return None
    best, score = None, 0
    for h in hits:
        if not h.get("previewUrl"):
            continue
        s = _sim(title, h.get("trackName")) * 0.6 + _sim(artist, h.get("artistName")) * 0.4
        if s > score:
            best, score = h, s
    if not best or score < 0.72:
        return None
    return {"url": best["previewUrl"], "title": f'{best.get("artistName")} – {best.get("trackName")}',
            "page": best.get("trackViewUrl")}


def _download(url, dest):
    with httpx.stream("GET", url, timeout=30, follow_redirects=True) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return dest


def fetch_youtube(query_or_url, workdir):
    """Download audio with yt-dlp. Returns (path, title, url)."""
    try:
        import yt_dlp
    except ImportError as e:
        raise AnalyzeError("yt-dlp isn't installed") from e
    target = query_or_url if query_or_url.startswith("http") else f"ytsearch1:{query_or_url}"
    opts = {"format": "bestaudio[filesize<40M]/bestaudio/best", "outtmpl": os.path.join(workdir, "yt.%(ext)s"),
            "quiet": True, "no_warnings": True, "noplaylist": True, "max_filesize": 60_000_000,
            "match_filter": lambda info, incomplete=False: "too long" if (info.get("duration") or 0) > 1500 else None}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=True)
        if info.get("entries"):
            info = info["entries"][0]
        path = ydl.prepare_filename(info)
    if not os.path.exists(path):
        cands = [os.path.join(workdir, f) for f in os.listdir(workdir) if f.startswith("yt.")]
        if not cands:
            raise AnalyzeError("YouTube download failed")
        path = cands[0]
    return path, info.get("title"), info.get("webpage_url")


def decode(path, start=None, seconds=None):
    """Any audio file -> mono float32 at 44.1 kHz via ffmpeg."""
    if not shutil.which("ffmpeg"):
        raise AnalyzeError("ffmpeg isn't installed")
    cmd = ["ffmpeg", "-v", "error"]
    if start:
        cmd += ["-ss", str(start)]
    cmd += ["-i", path]
    if seconds:
        cmd += ["-t", str(seconds)]
    cmd += ["-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, timeout=120)
    if out.returncode != 0 or not out.stdout:
        raise AnalyzeError("Couldn't decode the audio")
    return np.frombuffer(out.stdout, dtype=np.float32)


def duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30)
        return float(out.stdout.strip())
    except Exception:
        return None


# ------------------------------------------------------------------ analysis
def analyze_samples(x):
    if len(x) < SR * 8:
        raise AnalyzeError("Not enough audio to analyze")
    try:
        import essentia.standard as es
        bpm, _beats, conf, _, _ = es.RhythmExtractor2013(method="multifeature")(x)
        key, scale, strength = es.KeyExtractor(profileType="edma")(x)
        return {"bpm": float(bpm), "bpm_conf": float(min(conf / 5.32, 1.0)),
                "tonic": key, "scale": scale, "key_conf": float(strength), "engine": "essentia"}
    except ImportError:
        return _analyze_numpy(x)


def _analyze_numpy(x):
    """Fallback: onset-envelope autocorrelation for tempo; chroma + key profiles for key."""
    from scipy.signal import stft
    hop = 512
    f, t, Z = stft(x, fs=SR, nperseg=2048, noverlap=2048 - hop)
    mag = np.abs(Z)
    # tempo
    flux = np.maximum(np.diff(np.log1p(mag), axis=1), 0).sum(axis=0)
    flux = flux - flux.mean()
    ac = np.correlate(flux, flux, "full")[len(flux) - 1:]
    fps = SR / hop
    lags = np.arange(len(ac))
    bpms = 60 * fps / np.maximum(lags, 1)
    ok = (bpms >= 70) & (bpms <= 180)
    lag = lags[ok][np.argmax(ac[ok])]
    bpm = 60 * fps / lag
    conf = float(ac[lag] / (ac[0] + 1e-9))
    # key
    freqs = f[1:]
    pc = np.round(12 * np.log2(freqs / 440.0) + 9).astype(int) % 12
    band = (freqs > 60) & (freqs < 5000)
    chroma = np.array([mag[1:][band & (pc == i)].sum() for i in range(12)])
    chroma = chroma / (chroma.sum() + 1e-9)
    major = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
    minor = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
    best = (-2, None, None)
    for i in range(12):
        for prof, scale in ((major, "major"), (minor, "minor")):
            r = np.corrcoef(chroma, np.roll(prof, i))[0, 1]
            if r > best[0]:
                best = (r, NOTES[i], scale)
    return {"bpm": float(bpm), "bpm_conf": max(0.0, min(conf, 1.0)), "tonic": best[1], "scale": best[2],
            "key_conf": float(max(best[0], 0)), "engine": "numpy"}


def tidy(res):
    """Round, add Camelot, and flag likely half/double-time readings."""
    bpm = res["bpm"]
    alt = None
    if bpm < 88:
        alt = bpm * 2
    elif bpm > 165:
        alt = bpm / 2
    cam = camelot(res["tonic"], res["scale"])
    return {**res, "bpm": round(bpm, 1), "alt_bpm": round(alt, 1) if alt else None, "key": cam,
            "key_name": f'{ENHARMONIC.get(res["tonic"], res["tonic"])} {res["scale"]}'}


def analyze_apple(ap):
    """Download one Apple preview and work out its BPM and key."""
    work = tempfile.mkdtemp(prefix="rh-")
    try:
        res = tidy(analyze_samples(decode(_download(ap["url"], os.path.join(work, "preview.m4a")))))
        return {**res, "source": "apple", "source_title": ap["title"], "source_url": ap["page"]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def analyze_track(artist, title, video_url=None, allow_youtube=True, progress=lambda m: None, length=None, listen=False, need_key=False):
    """BPM and key (Camelot) with source info: looked up on ReccoBeats, else worked out from audio (Apple, then YouTube).
    listen: skip the lookup and go by the audio. need_key: an answer without a key won't do, so keep looking."""
    if not listen:
        progress("Looking it up on ReccoBeats")
        try:
            res = find_recco(artist, title, length)
        except LookupBusy:
            res = None
        if res and (res.get("key") or not need_key):
            return res
    work = tempfile.mkdtemp(prefix="rh-")
    try:
        progress("Looking for an Apple preview")
        ap = find_apple(artist, title)
        if ap:
            path = _download(ap["url"], os.path.join(work, "preview.m4a"))
            progress("Analyzing the Apple preview")
            res = tidy(analyze_samples(decode(path)))
            return {**res, "source": "apple", "source_title": ap["title"], "source_url": ap["page"]}
        if not allow_youtube:
            raise AnalyzeError("Not on Apple Music, and YouTube is turned off")
        progress("Not on Apple. Grabbing the YouTube audio")
        path, ytitle, yurl = fetch_youtube(video_url or f"{artist} {title}", work)
        d = duration(path) or 0
        # Skip intros: analyze up to 2 minutes from ~25% in.
        start = max(0, d * 0.25) if d > 150 else 0
        progress("Analyzing the YouTube audio")
        res = tidy(analyze_samples(decode(path, start=start, seconds=120)))
        return {**res, "source": "youtube" if video_url else "youtube_search", "source_title": ytitle,
                "source_url": yurl}
    finally:
        shutil.rmtree(work, ignore_errors=True)
