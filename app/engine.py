"""The dig engine.

1. Build a taste profile from seed records: labels you return to, artists,
   credited people (remixers, producers, engineers, players), styles, era.
2. Expand outward: pull discographies of the strongest labels/people.
3. Pre-score candidates by how many of your threads lead to them.
4. Read full details for the best ones and re-score on credits, styles,
   era and how well known the record is.

`adventure` (0..1): low = close to what you own, well-loved records.
                    high = follows credits further, favors obscure records and new names.
`depth` (1..3): how many threads to pull and how many records to inspect.
"""
import math
import random
import re
import statistics
from collections import defaultdict

SKIP_ARTISTS = {194, 355, 118760}   # Various, Unknown Artist, No Artist
CREDIT_SKIP = ("design", "artwork", "art direction", "photo", "layout", "liner", "letter", "illustrat",
               "management", "legal", "a&r", "booking", "coordinat", "translat", "cover", "sleeve",
               "graphic", "typograph", "logo", "copyright", "executive", "manufactur", "distribut",
               "market", "pressed", "printed", "concept", "other", "notes", "compiled", "dedicat",
               "thanks", "model", "stylist", "edited by")


def role_weight(role):
    r = (role or "").lower()
    if any(s in r for s in CREDIT_SKIP):
        return 0
    if any(s in r for s in ("remix", "producer", "produced", "mixed by", "arranged", "written", "composed",
                            "edit", "rework", "dub")):
        return 1.0
    if any(s in r for s in ("mastered", "lacquer", "cut by")):
        return 0.25   # mastering/cutting engineers touch thousands of records
    if any(s in r for s in ("engineer", "recorded", "programmed")):
        return 0.6
    return 0.7       # players: keyboards, bass, vocals, percussion...


def _norm(s):
    s = re.sub(r"\(\d+\)", "", (s or "").lower())        # Discogs "Name (2)" disambiguation
    return re.sub(r"[^a-z0-9]+", "", s)


def _skip_label(name):
    n = (name or "").lower()
    return n.startswith("not on label") or n in ("", "none", "white label")


def _credits(rel):
    """Yield (id, name, role) for every credited person, release-level and per track."""
    for a in rel.get("extraartists") or []:
        yield a.get("id"), a.get("name"), a.get("role")
    for t in rel.get("tracklist") or []:
        for a in t.get("extraartists") or []:
            yield a.get("id"), a.get("name"), a.get("role")


_STOP = {"mix", "the", "a", "an", "and", "feat", "ft", "featuring", "vs", "with", "of", "version", "official", "video",
         "audio", "hd", "hq", "vinyl", "rip", "full", "track", "lyrics", "music"}


def _tokens(s):
    s = re.sub(r"['’`]", "", (s or "").lower())
    s = re.sub(r"\(\d+\)", " ", s)
    return [w for w in re.split(r"[^a-z0-9]+", s) if w]


def match_videos(tracks, videos):
    """Pair tracks with the YouTube videos embedded on the Discogs release.

    Records like 'Stage One (Space Manoeuvre's Separation Mix)' / 'Stage One (Shan Remix)' share most words,
    so matching uses each track's *distinctive* words (the mix names), then assigns the best pairs overall.
    """
    vids = [v for v in videos or [] if v.get("uri")]
    if not tracks or not vids:
        return [{**t, "video": None} for t in tracks]
    ttoks = [set(_tokens(t.get("title"))) - _STOP for t in tracks]
    common = set.intersection(*ttoks) if len(ttoks) > 1 else set()
    vtoks = [set(_tokens(v.get("title"))) for v in vids]
    pairs = []
    for i, t in enumerate(tracks):
        dist = ttoks[i] - common
        for j, vt in enumerate(vtoks):
            if dist:
                sc = len(dist & vt) / len(dist)
            else:      # every word is shared (e.g. "High" + "High (Original Mix)"): use whole-title overlap
                sc = len(ttoks[i] & vt) / max(len(ttoks[i]), 1) * 0.9
                if len(vt - common - _STOP - set(_tokens(t.get("artist") or ""))) > 3:
                    sc -= 0.2      # the video is clearly about some other version
            pos = (t.get("position") or "").lower()
            if pos and pos in vt:
                sc += 0.15
            pairs.append((sc, i, j))
    pairs.sort(key=lambda p: -p[0])
    got, used_t, used_v = {}, set(), set()
    for sc, i, j in pairs:
        if sc < 0.5 or i in used_t or j in used_v:
            continue
        got[i] = j; used_t.add(i); used_v.add(j)
    left_t = [i for i in range(len(tracks)) if i not in used_t]
    left_v = [j for j in range(len(vids)) if j not in used_v]
    if len(left_t) == 1 and len(left_v) == 1 and len(tracks) == len(vids):
        got[left_t[0]] = left_v[0]      # the last one standing
    return [{**t, "video": vids[got[i]]["uri"] if i in got else None} for i, t in enumerate(tracks)]


def summarize(rel):
    imgs = rel.get("images") or []
    labels = rel.get("labels") or [{}]
    fmts = rel.get("formats") or []
    comm = rel.get("community") or {}
    return {
        "id": rel.get("id"),
        "title": rel.get("title"),
        "artist": ", ".join(re.sub(r" \(\d+\)$", "", a.get("name", "")) for a in rel.get("artists") or []),
        "year": rel.get("year"),
        "label": re.sub(r" \(\d+\)$", "", labels[0].get("name") or ""),
        "catno": labels[0].get("catno"),
        "thumb": (imgs[0].get("uri150") if imgs else None) or rel.get("thumb"),
        "cover": imgs[0].get("uri") if imgs else None,
        "images": [{"uri": i.get("uri"), "thumb": i.get("uri150"), "type": i.get("type"), "w": i.get("width"), "h": i.get("height")}
                   for i in imgs if i.get("uri")][:24],
        "styles": rel.get("styles") or [],
        "genres": rel.get("genres") or [],
        "format": ", ".join(filter(None, [f.get("name") for f in fmts] +
                                [d for f in fmts for d in (f.get("descriptions") or [])][:3])),
        "have": comm.get("have"),
        "want": comm.get("want"),
        "lowest_price": rel.get("lowest_price"),
        "rating": (comm.get("rating") or {}).get("average"),
        "votes": (comm.get("rating") or {}).get("count"),
        "num_for_sale": rel.get("num_for_sale"),
        "videos": [{"uri": v.get("uri"), "title": v.get("title")} for v in rel.get("videos") or []],
        "tracklist": match_videos(
            [{"position": t.get("position"), "title": t.get("title"), "duration": t.get("duration"),
              "artist": ", ".join(_clean(a.get("name")) for a in t.get("artists") or []) or None}
             for t in rel.get("tracklist") or [] if t.get("type_", "track") == "track"],
            rel.get("videos")),
        "master_id": rel.get("master_id"),
        "artists": [{"id": a.get("id"), "name": _clean(a.get("name"))} for a in rel.get("artists") or []
                    if a.get("id") not in SKIP_ARTISTS],
        "labels": [{"id": l.get("id"), "name": _clean(l.get("name")), "catno": l.get("catno")}
                   for l in rel.get("labels") or [] if not _skip_label(l.get("name"))],
        "country": rel.get("country"),
        "uri": rel.get("uri") or f"https://www.discogs.com/release/{rel.get('id')}",
    }


class Profile:
    def __init__(self, releases):
        self.w = defaultdict(float)      # (kind, id|name) -> weight
        self.names = {}
        self.alias_src = {}      # alias artist id -> (original id, original name, relation)
        self.artist_names = set()
        years = []
        for rel in releases:
            seen_labels = set()
            for l in rel.get("labels") or []:
                if l.get("id") and not _skip_label(l.get("name")) and l["id"] not in seen_labels:
                    seen_labels.add(l["id"])
                    self.w[("label", l["id"])] += 1
                    self.names[("label", l["id"])] = re.sub(r" \(\d+\)$", "", l.get("name", ""))
            for a in rel.get("artists") or []:
                if a.get("id") and a["id"] not in SKIP_ARTISTS:
                    self.w[("artist", a["id"])] += 1
                    self.names[("artist", a["id"])] = re.sub(r" \(\d+\)$", "", a.get("name", ""))
                    self.artist_names.add(_norm(a.get("name")))
            best = {}
            for cid, name, role in _credits(rel):
                rw = role_weight(role)
                if cid and cid not in SKIP_ARTISTS and rw > best.get(cid, (0,))[0]:
                    best[cid] = (rw, name, role)
            for cid, (rw, name, role) in best.items():
                self.w[("credit", cid)] += rw
                self.names[("credit", cid)] = re.sub(r" \(\d+\)$", "", name or "")
            for s in rel.get("styles") or []:
                self.w[("style", s)] += 1
            for g in rel.get("genres") or []:
                self.w[("genre", g)] += 1
            if rel.get("year"):
                years.append(rel["year"])
        self.n = len(releases)
        self.year = statistics.median(years) if years else None
        styles = [v for (k, _), v in self.w.items() if k == "style"]
        self.max_style = max(styles) if styles else 1

    def top(self, kind, n=8):
        items = [(k, v) for k, v in self.w.items() if k[0] == kind]
        items.sort(key=lambda kv: -kv[1])
        return [{"name": self.names.get(k, k[1]), "weight": round(v, 1)} for k, v in items[:n]]


def _type_factor(kind, adv):
    return {"label": 1.0, "artist": 1.0 - 0.5 * adv, "credit": 0.5 + 0.8 * adv, "alias": 0.8 + 0.3 * adv}[kind]


def _pick_threads(prof, adv, depth, rng):
    n = {1: 8, 2: 14, 3: 22}[depth]
    small = prof.n < 6
    cands = []
    for (kind, eid), w in prof.w.items():
        if kind not in ("label", "artist", "credit"):
            continue
        if not small and w < 1 and kind != "credit":
            continue
        score = (w ** 1.3) * _type_factor(kind, adv)
        if score > 0:
            cands.append(((kind, eid), score))
    cands.sort(key=lambda c: -c[1])
    pool = cands[: n * 3]
    # Weighted sampling without replacement: every dig pulls slightly different threads.
    keyed = sorted(pool, key=lambda c: -(rng.random() ** (1.0 / c[1])))
    return [c[0] for c in keyed[:n]]


def _why(kind, prof, key):
    name = prof.names.get(key, "?")
    w = prof.w.get(key, 0)
    if kind == "alias":
        oid, oname, rel = prof.alias_src.get(key[1], (None, "?", "alias"))
        return f"{name} — {'alias' if rel == 'alias' else 'group'} of {oname}"
    if kind == "label":
        return f"On {name}" + (f" ({int(w)} of your records)" if w >= 2 else "")
    if kind == "artist":
        return f"{name}" + (f" ({int(w)} of yours)" if w >= 2 else " — on one of yours")
    return f"{name} credited" + (f" (on {math.ceil(w)} of yours)" if w >= 1.5 else "")


def dedupe_key(artist, title):
    return _norm(artist) + "|" + _norm(title)


def _chip(kind, prof, key):
    """Chips are clickable in the UI: k/id say which page they open."""
    name = prof.names.get(key, "?")
    if kind == "label":
        return {"t": f"On {name}", "k": "label", "id": key[1], "name": name, "c": "on"}
    if kind == "alias":
        oid, oname, rel = prof.alias_src.get(key[1], (key[1], name, "alias"))
        t = f"Alias of {oname}" if rel == "alias" else f"Group with {oname}"
        return {"t": t, "k": "artist", "id": oid, "name": oname, "c": "alias"}
    return {"t": f"Via {name}", "k": "artist", "id": key[1], "name": name, "c": "via"}


def _clean(name):
    return re.sub(r" \(\d+\)$", "", name or "")


def basic_to_rel(bi, rid=None):
    """Discogs collection 'basic_information' -> the release-shaped dict Profile understands."""
    return {"id": rid or bi.get("id"), "title": bi.get("title"), "year": bi.get("year"),
            "artists": bi.get("artists") or [], "labels": bi.get("labels") or [],
            "styles": bi.get("styles") or [], "genres": bi.get("genres") or [],
            "formats": bi.get("formats") or [], "thumb": bi.get("thumb"), "images": [],
            "uri": f"https://www.discogs.com/release/{rid or bi.get('id')}"}


def rel_formats(rel):
    return {f.get("name") for f in rel.get("formats") or [] if f.get("name")}


def filter_base(releases, keep=(), drop=(), text="", year_from=None, year_to=None, fmt=None):
    """Narrow the seed records. keep: must have at least one of these styles. drop: none of these."""
    keep, drop, text = set(keep or ()), set(drop or ()), (text or "").lower().strip()
    out = []
    for r in releases:
        styles = set(r.get("styles") or []) | set(r.get("genres") or [])
        if keep and not styles & keep:
            continue
        if drop and styles & drop:
            continue
        if text:
            hay = " ".join([r.get("title") or ""] + [a.get("name", "") for a in r.get("artists") or []] +
                           [l.get("name", "") for l in r.get("labels") or []]).lower()
            if text not in hay:
                continue
        y = r.get("year") or 0
        if year_from and (not y or y < int(year_from)):
            continue
        if year_to and (not y or y > int(year_to)):
            continue
        if fmt and fmt != "Any" and fmt not in rel_formats(r):
            continue
        out.append(r)
    return out


def base_stats(releases):
    styles = defaultdict(int)
    formats = defaultdict(int)
    years = [r.get("year") for r in releases if r.get("year")]
    for r in releases:
        for st in r.get("styles") or []:
            styles[st] += 1
        for f in rel_formats(r):
            formats[f] += 1
    return {"count": len(releases),
            "styles": [{"name": k, "count": v} for k, v in sorted(styles.items(), key=lambda kv: -kv[1])],
            "formats": [{"name": k, "count": v} for k, v in sorted(formats.items(), key=lambda kv: -kv[1])],
            "years": [min(years), max(years)] if years else None}


def dig(client, seed_releases, exclude_ids, adventure=0.4, depth=2, progress=lambda p, m: None, rng=None,
        exclude_keys=frozenset(), own_artists=frozenset(), own_labels=frozenset(),
        new_only=False, vinyl_only=False):
    """exclude_keys: dedupe_key()s of records you own, so other pressings of them are skipped too.
    own_artists: normalized artist names in *your* collection (for the NEW ARTIST badge)."""
    rng = rng or random.Random()
    adv = max(0.0, min(1.0, float(adventure)))
    depth = int(max(1, min(3, depth)))
    prof = Profile(seed_releases)
    if prof.n == 0:
        return {"results": [], "profile": {}, "threads": []}

    threads = _pick_threads(prof, adv, depth, rng)
    pool = {}   # dedupe key -> candidate

    # Follow artists' other names: aliases and the groups they're in (e.g. Ian Pooley -> Bluelite).
    if hasattr(client, "entity"):
        alias_keys, budget = [], {1: 2, 2: 4, 3: 7}[depth]
        for key in [t for t in threads if t[0] in ("artist", "credit")][:budget]:
            info = client.entity("artist", key[1]) or {}
            for rel, lst in (("alias", info.get("aliases") or []), ("group", info.get("groups") or [])):
                for a in lst[:2]:
                    aid = a.get("id")
                    if not aid or aid in SKIP_ARTISTS or ("artist", aid) in prof.w or ("alias", aid) in prof.w:
                        continue
                    akey = ("alias", aid)
                    prof.w[akey] = prof.w[key] * (0.8 if rel == "alias" else 0.6)
                    prof.names[akey] = _clean(a.get("name"))
                    prof.alias_src[aid] = (key[1], prof.names.get(key, "?"), rel)
                    alias_keys.append(akey)
        threads = threads + alias_keys[: budget * 2]

    for i, key in enumerate(threads):
        kind, eid = key
        progress(0.05 + 0.4 * i / max(len(threads), 1), f"Pulling thread: {prof.names.get(key, eid)}")
        if kind == "label":
            data = client.label_releases(eid) or {}
            pages = data.get("pagination", {}).get("pages", 1)
            items = list(data.get("releases", []))
            if depth >= 2 and pages > 1:     # dig into the back catalog too
                more = client.label_releases(eid, rng.randint(2, min(pages, 10))) or {}
                items += more.get("releases", [])
            for it in items:
                it.setdefault("label", prof.names.get(key))
        else:
            data = client.artist_releases(eid) or {}
            items = list(data.get("releases", []))
        base = prof.w[key] ** 1.1 * _type_factor(kind, adv)
        for it in items:
            role = it.get("role", "Main")
            if role == "UnofficialRelease":
                continue
            rid = it.get("main_release") if it.get("type") == "master" else it.get("id")
            if not rid or rid in exclude_ids:
                continue
            dk = dedupe_key(it.get("artist"), it.get("title"))
            if dk in exclude_keys:
                continue
            c = pool.setdefault(dk, {"rid": rid, "item": it, "hits": {}})
            role_f = 1.0 if role == "Main" else 0.9 if role in ("Remix", "Producer", "Production") else 0.6
            c["hits"][key] = max(c["hits"].get(key, 0), base * role_f)

    # Pre-score
    for c in pool.values():
        s = sum(c["hits"].values())
        s *= 1 + 0.6 * (len(c["hits"]) - 1)
        if _norm(c["item"].get("artist")) in prof.artist_names:
            s *= 1 - 0.55 * adv          # adventurous digs favor names you don't have yet
        if adv > 0.3:
            s *= 0.7 + 0.6 * rng.random() * adv   # a little shuffle so deep digs surprise you
        c["pre"] = s
    ranked = sorted(pool.values(), key=lambda c: -c["pre"])
    k = {1: 20, 2: 32, 3: 45}[depth]
    limit = {1: 40, 2: 80, 3: 120}[depth]
    to_check = ranked[:k]

    def base_card(c):
        hits = sorted(c["hits"].items(), key=lambda kv: -kv[1])
        return {"chips": [_chip(key[0], prof, key) for key, _ in hits][:3],
                "reasons": {_why(key[0], prof, key): v for key, v in hits},
                "thread": hits[0][0]}

    results, ratios = [], []
    for i, c in enumerate(to_check):
        progress(0.45 + 0.5 * i / max(len(to_check), 1), f"Listening closer: {c['item'].get('title', '')}")
        rel = client.release(c["rid"])
        if not rel or rel.get("id") in exclude_ids:
            continue
        bc = base_card(c)
        reasons, chips = bc["reasons"], bc["chips"]
        score = c["pre"]

        # Second-order: people on this record who are also on yours.
        seen = set()
        for cid, name, role in _credits(rel):
            if cid in seen or cid in SKIP_ARTISTS:
                continue
            seen.add(cid)
            for kind in ("credit", "artist"):
                key = (kind, cid)
                if key in prof.w and key not in c["hits"]:
                    v = prof.w[key] * 0.6 * max(role_weight(role), 0.3) * _type_factor("credit", adv)
                    score += v
                    reasons[f"{prof.names.get(key)} — {role}"] = v
                    if len(chips) < 4 and f"Via {prof.names.get(key)}" not in [c["t"] for c in chips]:
                        chips.append({"t": f"Via {prof.names.get(key)}", "k": "artist", "id": cid,
                                      "name": prof.names.get(key), "c": "via"})
        for l in rel.get("labels") or []:
            key = ("label", l.get("id"))
            if key in prof.w and key not in c["hits"]:
                v = prof.w[key] * 0.5
                score += v
                reasons[_why("label", prof, key)] = v
                if len(chips) < 4:
                    chips.append(_chip("label", prof, key))

        styles = rel.get("styles") or []
        if styles:
            sim = sum(prof.w.get(("style", s), 0) / prof.max_style for s in styles) / math.sqrt(len(styles))
            score += sim * 2.0 * (1 - 0.4 * adv)
            shared = [s for s in styles if ("style", s) in prof.w]
            if shared:
                reasons["Styles you play: " + ", ".join(shared[:3])] = sim
        genres_hit = any(("genre", g) in prof.w for g in rel.get("genres") or [])
        if not genres_hit and not any(("style", s) in prof.w for s in styles):
            score *= 0.3 + 0.5 * adv     # off-genre only gets through when you ask for it

        comm = rel.get("community") or {}
        have, want = comm.get("have", 0) or 0, comm.get("want", 0) or 0
        score *= 1 / (1 + adv * 0.35 * math.log10(have + 1))
        score *= 1 + 0.25 * min(want / (have + 1), 2) * (1 - adv)
        if prof.year and rel.get("year"):
            dy = rel["year"] - prof.year
            score *= math.exp(-((dy / 25) ** 2) * (1 - adv) * 0.6)

        if c["pre"] > 0:
            ratios.append(score / c["pre"])
        s = summarize(rel)
        s.update(raw=score, chips=chips, thread=bc["thread"], lean=False,
                 reasons=[r for r, _ in sorted(reasons.items(), key=lambda kv: -kv[1])][:5])
        if not s["thumb"]:
            s["thumb"] = c["item"].get("thumb")
        results.append(s)

    # Lean results: everything else in the pool, scored from list data only.
    # "Load ratings & prices" in the UI fills these in on demand.
    factor = statistics.median(ratios) * 0.85 if ratios else 1.0
    for c in ranked[k:]:
        it = c["item"]
        bc = base_card(c)
        results.append({
            "id": c["rid"], "title": it.get("title"), "artist": _clean(it.get("artist")),
            "year": it.get("year") or None, "label": _clean(it.get("label")), "catno": it.get("catno"),
            "thumb": it.get("thumb"), "cover": None, "styles": [], "genres": [], "format": it.get("format"),
            "have": None, "want": None, "videos": None, "tracklist": None,
            "uri": f"https://www.discogs.com/release/{c['rid']}",
            "raw": c["pre"] * factor, "chips": bc["chips"], "thread": bc["thread"], "lean": True,
            "artists": [{"id": None, "name": _clean(a)} for a in (it.get("artist") or "").split(", ") if a],
            "labels": [{"id": next((k[1] for k in c["hits"] if k[0] == "label"), None), "name": _clean(it.get("label"))}]
                      if it.get("label") else [],
            "reasons": [r for r, _ in sorted(bc["reasons"].items(), key=lambda kv: -kv[1])][:5],
        })

    def is_new(r):
        return bool(r.get("artist")) and not any(_norm(a) in own_artists for a in (r.get("artist") or "").split(", "))

    def is_vinyl(r):
        f = (r.get("format") or "").lower()
        if not f:
            return True          # unknown on lean results: give it the benefit of the doubt
        return any(k in f for k in ("vinyl", "lp", '12"', '7"', '10"', "12\u201d"))

    for r in results:
        r["new_artist"] = is_new(r)
    if new_only:
        results = [r for r in results if r["new_artist"]]
    if vinyl_only:
        results = [r for r in results if is_vinyl(r)]

    # Variety: no single thread hogs the results.
    results.sort(key=lambda r: -r["raw"])
    per_thread = defaultdict(int)
    final = []
    cap = max(4, limit // 6)
    for r in results:
        t = tuple(r.pop("thread"))
        if per_thread[t] >= cap:
            continue
        per_thread[t] += 1
        final.append(r)
        if len(final) >= limit:
            break
    top = max((r["raw"] for r in final), default=1) or 1
    for r in final:
        r["score"] = max(1, round(100 * r.pop("raw") / top))
    stats = {"results": len(final),
             "new_artists": sum(1 for r in final if r["new_artist"]),
             "new_labels": sum(1 for r in final if r.get("label") and _norm(r["label"]) not in own_labels),
             "threads": len(threads),
             "calls": getattr(client, "calls", 0), "cached": getattr(client, "cached", 0)}

    progress(1.0, f"Found {len(final)} records")
    return {
        "results": final,
        "threads": [prof.names.get(t, str(t[1])) + f" ({t[0]})" for t in threads],
        "profile": {"labels": prof.top("label"), "artists": prof.top("artist"),
                    "credits": prof.top("credit"), "styles": prof.top("style"), "records": prof.n},
        "api_calls": getattr(client, "calls", None),
        "stats": stats,
    }


def next_from(set_releases, candidates, n=12):
    """Rank your own records as follow-ons for a set: the last record counts most."""
    if not set_releases:
        return []
    weighted = list(set_releases) + [set_releases[-1]] * 3
    prof = Profile(weighted)
    in_set = {r.get("id") for r in set_releases}
    out = []
    for rel in candidates:
        if rel.get("id") in in_set:
            continue
        score, why = 0.0, []
        for l in rel.get("labels") or []:
            v = prof.w.get(("label", l.get("id")), 0)
            if v:
                score += v * 1.2
                why.append("On " + _clean(l.get("name")))
        for a in rel.get("artists") or []:
            v = prof.w.get(("artist", a.get("id")), 0)
            if v:
                score += v
                why.append("Via " + _clean(a.get("name")))
        for cid, name, role in _credits(rel):
            v = prof.w.get(("credit", cid), 0) or prof.w.get(("artist", cid), 0)
            if v and role_weight(role) >= 0.6:
                score += v * 0.8
                why.append("Via " + _clean(name))
        st = rel.get("styles") or []
        if st:
            score += 2 * sum(prof.w.get(("style", s), 0) / prof.max_style for s in st) / math.sqrt(len(st))
        if prof.year and rel.get("year"):
            score *= math.exp(-((rel["year"] - prof.year) / 15) ** 2 * 0.5)
        if score > 0:
            s = summarize(rel)
            s["score"] = score
            s["chips"] = list(dict.fromkeys(why))[:3]
            out.append(s)
    out.sort(key=lambda r: -r["score"])
    return out[:n]
