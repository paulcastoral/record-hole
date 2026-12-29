"""Which tracks need a person to look at them: no BPM, no key, or a scanned BPM that looks wrong.

The usual mistake is counting at half or double speed, so a doubtful BPM comes with the value it probably should be.
Only unconfirmed BPMs are questioned: anything typed in, ticked off or measured on a deck is left alone.
"""
import re
import statistics

# What's normal, by Discogs style. A record with several styles gets the widest range.
RANGES = [
    ((60, 125), "dub|reggae|roots|lovers rock|rocksteady|hip hop|boom bap|trip hop|downtempo|ambient|soul|rnb|rhythm & blues|r&b|folk|"
                "country|ballad|blues|gangsta|conscious|g-funk|instrumental hip-hop|new age|vaporwave|soft rock|acoustic"),
    ((88, 140), "funk|boogie|disco|electro|synth-pop|synthwave|freestyle|new jack|jazz-funk|afrobeat|highlife|balearic|cosmic|p.funk"),
    ((100, 160), "house|techno|garage|italo|trance|acid|minimal|breaks|breakbeat|hi nrg|euro|ebm|tribal|juke|leftfield|dubstep|grime"),
    ((75, 215), "punk|hardcore|metal|grind|thrash|drum n bass|jungle|new wave|post-punk|emo|ska|rock & roll|rockabilly|surf|garage rock|"
                "math rock|noise|indie|alternative|jazz|bop|swing|footwork|gabber|speedcore|bossa|samba|latin|salsa|psychedelic|prog|art rock|"
                "experimental|soundtrack|glam|power pop|krautrock|hard rock|classic rock|pop rock|arena|shoegaze|goth|industrial"),
]


REALLY_FAST = r"(^|\W)(punk|hardcore|metal|thrash|drum n bass|jungle|ska|footwork|gabber|speedcore|bop|swing)"


def normal_range(styles):
    got = [(r, s) for s in styles or [] for r, words in RANGES if re.search(rf"(^|\W)({words})", s.lower())]
    if not got:
        return None, None
    lo, hi = min(r[0] for r, _ in got), max(r[1] for r, _ in got)
    slow = next((s for r, s in got if r == RANGES[0][0]), None)
    if slow and hi > 140 and not any(re.search(REALLY_FAST, s.lower()) for s in styles):
        return (lo, 140), slow              # "Folk Rock, Classic Rock" at 144 is worth a second look
    return (lo, hi), got[0][1]


def number(v):
    try:
        return float(v) or None
    except (TypeError, ValueError):
        return None


def tidy(v):
    return f"{round(v, 1):g}"


def _plain(s):
    return re.sub(r"[^\w]+", " ", (s or "").lower()).strip()


def _near(a, b, by=0.04):
    return abs(a - b) <= b * by


def doubt(bpm, others, styles, copies=(), alt=None):
    """(why, suggested BPM or None) for a scanned BPM that looks off, else None. others: BPMs of the rest of the record."""
    if len(others) >= 2:
        mid = statistics.median(others)
        for fix in (bpm / 2, bpm * 2):
            if _near(fix, mid) and sum(_near(o, mid, 0.12) for o in others) * 2 > len(others):
                return f"Most of this record is around {tidy(mid)}", tidy(fix)
    for c in copies:
        for fix in (bpm / 2, bpm * 2):
            if _near(fix, c, 0.02):
                return f"Another copy of this track says {tidy(c)}", tidy(c)
    for c in copies:
        if not _near(bpm, c, 0.02):
            return f"Another copy of this track says {tidy(c)}", tidy(c)
    span, style = normal_range(styles)
    if span:
        lo, hi = span
        if bpm > hi:
            return f"Fast for {style}", tidy(bpm / 2) if lo <= bpm / 2 <= hi else None
        if bpm < lo:
            return f"Slow for {style}", tidy(bpm * 2) if lo <= bpm * 2 <= hi else None
        return None
    if number(alt):
        return "Could be half or double", tidy(number(alt))
    return None


def find(tracks):
    """tracks: rows from the Tracks library. Returns {check, no_bpm, no_key}; the last two are grouped by record."""
    recs, same = {}, {}
    rows = [t for t in tracks if t.get("position") and t.get("title")]
    for t in rows:
        recs.setdefault(t["release_id"], []).append(t)
        if number(t["bpm"]):
            same.setdefault((_plain(t["artist"]), _plain(t["title"])), []).append(t)
    check = []
    groups = {"no_bpm": [], "no_key": []}
    keep = ("release_id", "position", "title", "artist", "record", "label", "catno", "year", "thumb", "duration", "video", "bpm", "bpm_ok", "key")
    for rid, ts in recs.items():
        for t in ts:
            bpm = number(t["bpm"])
            if not bpm or t["bpm_ok"]:
                continue
            others = [number(o["bpm"]) for o in ts if o is not t and number(o["bpm"])]
            twins = [o for o in same.get((_plain(t["artist"]), _plain(t["title"])), []) if o["release_id"] != rid]
            twins.sort(key=lambda o: not o["bpm_ok"])       # a confirmed copy speaks first
            said = number(t.get("discogs_bpm"))
            d = (f"The Discogs page says {tidy(said)}", tidy(said)) if said and not _near(bpm, said, 0.02) else doubt(bpm, others, t.get("styles"), [number(o["bpm"]) for o in twins], t.get("alt_bpm"))
            if d:
                check.append({**{k: t.get(k) for k in keep}, "why": d[0], "suggest": d[1]})
        head = {k: ts[0].get(k) for k in ("release_id", "record", "record_artist", "label", "catno", "year", "thumb")}
        for name, miss in (("no_bpm", [t for t in ts if not number(t["bpm"])]), ("no_key", [t for t in ts if number(t["bpm"]) and not t["key"]])):
            if miss:
                groups[name].append({**head, "of": len(ts), "tracks": [{k: t.get(k) for k in keep} for t in miss]})
    order = lambda r: ((r.get("record_artist") or r.get("artist") or "").lower(), (r["record"] or "").lower())
    check.sort(key=lambda t: (order(t), t["position"]))
    for g in groups.values():
        g.sort(key=order)
    return {"tracks": len(rows), "with_bpm": sum(1 for t in rows if number(t["bpm"])), "confirmed": sum(1 for t in rows if number(t["bpm"]) and t["bpm_ok"]),
            "check": check, **groups}
