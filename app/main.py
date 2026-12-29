"""Record Hole web server. Run: uvicorn app.main:app --host 0.0.0.0 --port 8077"""
import csv
import io
import json
import os
import random
import re
import threading
import time
import traceback
import uuid
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, engine, sync
from .discogs import Discogs, DiscogsError

app = FastAPI(title="Record Hole")
STATIC = os.path.join(os.path.dirname(__file__), "static")

# ---------------------------------------------------------------- jobs
JOBS = {}


@app.exception_handler(DiscogsError)
@app.exception_handler(httpx.HTTPError)
def upstream_error(request: Request, e: Exception):
    """Say what went wrong with Discogs instead of a bare 'Internal Server Error'."""
    return JSONResponse({"detail": str(e) if isinstance(e, DiscogsError) else f"Couldn't reach a service this needs ({type(e).__name__})."}, 502)


def run_job(fn):
    for k, j in list(JOBS.items()):          # forget results nobody will ask for again
        if j["status"] != "running" and time.time() - j["at"] > 3600:
            JOBS.pop(k, None)
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "status": "running", "progress": 0.0, "message": "Starting", "result": None, "error": None, "at": time.time()}
    JOBS[jid] = job

    def progress(p, m):
        job["progress"], job["message"] = round(p, 3), m

    def target():
        try:
            job["result"] = fn(progress)
            job["status"] = "done"
        except (DiscogsError, ValueError) as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:  # noqa
            traceback.print_exc()
            job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"

    threading.Thread(target=target, daemon=True).start()
    return job


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    if jid not in JOBS:
        raise HTTPException(404, "No such job")
    return JOBS[jid]


# ---------------------------------------------------------------- helpers
def user_or_404(uid):
    u = db.q1("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404, "No such user")
    return u


def public_user(u):
    counts = db.q1("SELECT SUM(kind='collection') c, SUM(kind='want') w FROM items WHERE user_id=?", (u["id"],))
    return {"id": u["id"], "name": u["name"], "username": u["username"], "last_sync": u["last_sync"],
            "collection": counts["c"] or 0, "wants": counts["w"] or 0}


def owned_ids(uid):
    return {r["release_id"] for r in db.q("SELECT release_id FROM items WHERE user_id=?", (uid,))}


META_FIELDS = ("bpm", "mkey", "bpm_src", "key_src", "bpm_ok", "key_ok", "src_title", "src_url", "alt_bpm", "key_name")


def meta_public(m):
    if not m:
        return {"bpm": None, "key": None}
    return {"bpm": m["bpm"], "key": m["mkey"], "bpm_src": m["bpm_src"], "key_src": m["key_src"],
            "bpm_ok": bool(m["bpm_ok"]), "key_ok": bool(m["key_ok"]), "src_title": m["src_title"],
            "src_url": m["src_url"], "alt_bpm": m["alt_bpm"], "key_name": m["key_name"]}


def attach_meta(summ):
    """Add shared BPM/key (entered or analyzed, by anyone on this server) to each track."""
    if summ.get("tracklist"):
        meta = {m["position"]: m for m in db.q("SELECT * FROM track_meta WHERE release_id=?", (summ["id"],))}
        for t in summ["tracklist"]:
            t.update(meta_public(meta.get(t["position"])))
    return summ


def set_meta(rid, pos, uid, **vals):
    """One write path for BPM/key: logs before/after (for undo) and copies into every set using the track."""
    if not pos:
        return None
    cur = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
    before = {k: cur[k] for k in META_FIELDS} if cur else {k: None for k in META_FIELDS}
    after = {**before, **{k: v for k, v in vals.items() if k in META_FIELDS}}
    if after == before:
        return meta_public(cur)
    db.x("INSERT INTO track_meta(release_id, position) VALUES (?,?) ON CONFLICT(release_id, position) DO NOTHING", (rid, pos))
    db.x(f"UPDATE track_meta SET {', '.join(f'{k}=?' for k in META_FIELDS)}, updated_by=?, updated_at=? "
         "WHERE release_id=? AND position=?", (*[after[k] for k in META_FIELDS], uid, time.time(), rid, pos))
    db.x("INSERT INTO meta_log(release_id, position, before, after, user_id, created_at) VALUES (?,?,?,?,?,?)",
         (rid, pos, json.dumps(before), json.dumps(after), uid, time.time()))
    db.x("UPDATE set_items SET bpm=?, mkey=? WHERE release_id=? AND track_position=?", (after["bpm"], after["mkey"], rid, pos))
    return meta_public(db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos)))


def save_meta(rid, pos, bpm=None, key=None, uid=None):
    """Typed into a set row: counts as confirmed by a person."""
    vals = {}
    if bpm is not None:
        vals.update(bpm=bpm or None, bpm_src="manual" if bpm else None, bpm_ok=1 if bpm else 0, alt_bpm=None)
    if key is not None:
        vals.update(mkey=key or None, key_src="manual" if key else None, key_ok=1 if key else 0, key_name=None)
    set_meta(rid, pos, uid, **vals)


def card(rid):
    """Best summary we have for a release id, from cache only."""
    rel = db.cache_get(f"release:{rid}")
    if rel:
        return attach_meta(engine.summarize(rel))
    return db.cache_get(f"basic:{rid}") or {"id": rid, "title": f"Release {rid}"}


# ---------------------------------------------------------------- users
class NewUser(BaseModel):
    name: str
    token: str


@app.get("/api/users")
def list_users():
    return [public_user(u) for u in db.q("SELECT * FROM users ORDER BY name")]


@app.post("/api/users")
def add_user(body: NewUser):
    try:
        ident = Discogs(body.token.strip()).identity()
    except DiscogsError as e:
        raise HTTPException(400, str(e))
    uid = db.x("INSERT INTO users(name, username, token, created_at) VALUES (?,?,?,?)",
               (body.name.strip() or ident["username"], ident["username"], body.token.strip(), time.time()))
    return public_user(user_or_404(uid))


class UserPatch(BaseModel):
    name: str | None = None
    token: str | None = None


@app.patch("/api/users/{uid}")
def patch_user(uid: int, body: UserPatch):
    u = user_or_404(uid)
    if body.name is not None and body.name.strip():
        db.x("UPDATE users SET name=? WHERE id=?", (body.name.strip(), uid))
    if body.token:
        try:
            ident = Discogs(body.token.strip()).identity()
        except DiscogsError as e:
            raise HTTPException(400, str(e))
        if ident["username"].lower() != u["username"].lower():
            raise HTTPException(400, f"That token belongs to {ident['username']}, not {u['username']}. Add them as a new person instead.")
        db.x("UPDATE users SET token=? WHERE id=?", (body.token.strip(), uid))
    return public_user(user_or_404(uid))


@app.get("/api/users/{uid}/dismissed")
def dismissed_count(uid: int):
    return {"count": db.q1("SELECT COUNT(*) n FROM dismissed WHERE user_id=?", (uid,))["n"]}


@app.delete("/api/users/{uid}/dismissed")
def clear_dismissed(uid: int):
    db.x("DELETE FROM dismissed WHERE user_id=?", (uid,))
    return {"ok": True}


@app.delete("/api/users/{uid}")
def delete_user(uid: int):
    for t in ("items", "folders", "found", "dismissed", "digs", "digital", "shown", "user_prefs"):
        db.x(f"DELETE FROM {t} WHERE user_id=?", (uid,))
    db.x("DELETE FROM dcrate_items WHERE crate_id IN (SELECT id FROM dcrates WHERE user_id=?)", (uid,))
    db.x("DELETE FROM dcrates WHERE user_id=?", (uid,))
    db.x("DELETE FROM set_items WHERE set_id IN (SELECT id FROM sets WHERE user_id=?)", (uid,))
    db.x("DELETE FROM sets WHERE user_id=?", (uid,))
    db.x("DELETE FROM users WHERE id=?", (uid,))
    decks.ROOMS.pop(uid, None)
    return {"ok": True}


@app.post("/api/users/{uid}/sync")
def start_sync(uid: int):
    u = user_or_404(uid)
    return run_job(lambda p: sync.sync_user(u, p))


@app.get("/api/users/{uid}/folders")
def folders(uid: int):
    return db.q("SELECT folder_id, name, count FROM folders WHERE user_id=? AND folder_id != 0 ORDER BY name", (uid,))


@app.get("/api/users/{uid}/library")
def library(uid: int, kind: str = "collection"):
    rows = db.q("SELECT release_id, folder_id, added FROM items WHERE user_id=? AND kind=? ORDER BY added DESC",
                (uid, kind))
    return [{**card(r["release_id"]), "folder_id": r["folder_id"], "added": r["added"]} for r in rows]


# ---------------------------------------------------------------- dig
def rel_for(rid):
    """Full release if cached, else the collection's basic info shaped like a release."""
    rel = db.cache_get(f"release:{rid}")
    if rel:
        return rel
    bi = db.cache_get(f"bi:{rid}")
    return engine.basic_to_rel(bi, rid) if bi else None


def kw_tokens(kw):
    return [w for w in re.split(r"[^a-z0-9]+", (kw or "").lower()) if len(w) > 2]


GENRES = {"electronic", "funk / soul", "funk", "soul", "jazz", "rock", "pop", "hip hop", "reggae", "latin", "blues",
          "folk, world, & country", "classical", "stage & screen", "children's", "non-music", "brass & military"}
STYLES = {"disco", "boogie", "house", "deep house", "garage house", "chicago house", "acid house", "techno", "detroit techno",
          "electro", "italo-disco", "italo disco", "synth-pop", "new wave", "post-punk", "funk", "p.funk", "soul", "rhythm & blues",
          "gospel", "jazz-funk", "soul-jazz", "fusion", "latin jazz", "bossa nova", "samba", "salsa", "afrobeat",
          "highlife", "reggae", "dub", "dancehall", "lovers rock", "ska", "rocksteady", "boom bap", "breaks",
          "breakbeat", "downtempo", "ambient", "balearic", "leftfield", "nu-disco", "disco polo", "euro house", "hi nrg",
          "freestyle", "new jack swing", "contemporary r&b", "swing", "big band", "easy listening", "lounge", "exotica",
          "psychedelic rock", "garage rock", "rock & roll", "rockabilly", "doo wop", "surf", "country", "bluegrass",
          "novelty", "comedy", "holiday", "spoken word", "soundtrack", "musical", "library", "minimal", "tech house",
          "progressive house", "trance", "drum n bass", "jungle", "uk garage", "dubstep", "industrial", "ebm", "synthwave"}


def kw_terms(kw):
    """'holiday + christmas + disco' -> words to search (any of them) and styles/genres the records must have."""
    words, styles, genres = [], [], []
    for part in [p.strip() for p in re.split(r"\s*\+\s*", kw or "") if p.strip()]:
        low = part.lower().replace("’", "'")
        if low in STYLES and low not in ("holiday",):
            styles.append(next((s for s in STYLE_NAMES if s.lower().replace("-", " ") == low.replace("-", " ")), part.title()))
        elif low in GENRES:
            genres.append("Children's" if low == "children's" else part.title())
        else:
            words.append(part)
    # only styles ("disco + funk"): "" means browse those styles, not search for the literal text
    return words or ([""] if styles or genres else [kw]), styles, genres


STYLE_NAMES = ["Disco", "Boogie", "House", "Deep House", "Garage House", "Chicago House", "Acid House", "Techno", "Detroit Techno",
               "Electro", "Italo-Disco", "Synth-pop", "New Wave", "Post-Punk", "Funk", "P.Funk", "Soul", "Rhythm & Blues", "Gospel",
               "Jazz-Funk", "Soul-Jazz", "Fusion", "Latin Jazz", "Bossa Nova", "Samba", "Salsa", "Afrobeat", "Highlife", "Reggae",
               "Dub", "Dancehall", "Lovers Rock", "Ska", "Rocksteady", "Boom Bap", "Breaks", "Breakbeat", "Downtempo", "Ambient",
               "Balearic", "Leftfield", "Nu-Disco", "Euro House", "Hi NRG", "Freestyle", "New Jack Swing", "Contemporary R&B",
               "Swing", "Big Band", "Easy Listening", "Lounge", "Exotica", "Psychedelic Rock", "Garage Rock", "Rock & Roll",
               "Rockabilly", "Doo Wop", "Surf", "Country", "Bluegrass", "Novelty", "Comedy", "Spoken Word", "Soundtrack", "Musical",
               "Library", "Minimal", "Tech House", "Progressive House", "Trance", "Drum n Bass", "Jungle", "UK Garage", "Dubstep",
               "Industrial", "EBM", "Synthwave"]


def kw_parse(val):
    """'deep|holiday' -> ('deep', 'holiday'); plain 'holiday' -> ('popular', 'holiday')."""
    mode, sep, kw = val.partition("|")
    return (mode, kw) if sep and mode in ("popular", "mix", "deep") else ("popular", val)


def kw_order(hits, mode):
    pop = lambda h: (h.get("have") or 0) + 2 * (h.get("want") or 0)
    popular = sorted(hits, key=lambda h: -pop(h))
    if mode == "popular":
        return popular
    # deep cuts: fewest owners first, the sought-after ones (wants) ahead of the ignored ones
    deep = sorted(hits, key=lambda h: ((h.get("have") or 0) - 0.5 * min(h.get("want") or 0, h.get("have") or 0), -(h.get("want") or 0)))
    if mode == "deep":
        return deep
    out, seen = [], set()
    for a, b in zip(deep, popular):   # mix: alternate an obscure one and a well-known one
        for h in (a, b):
            if h["id"] not in seen:
                seen.add(h["id"]); out.append(h)
    return out


def keyword_hits(d, kw, vinyl=True, pages=4):
    """Discogs releases matching a keyword in the title/artist/label *or* a track title, most collected first.
    Each hit is cached as basic info so the sidebar can count and narrow them like any other base."""
    ck = f"kw:{'v' if vinyl else 'a'}:{kw.lower().strip()}"
    hit = db.cache_get(ck, ttl=60 * 60 * 24)
    if hit:
        return hit
    items = {}
    words, styles, genres = kw_terms(kw)
    per = max(1, pages // len(words)) if len(words) > 1 else pages
    for word in words:
      for field in ("q", "track") if word else ("q",):
        for page in range(1, per + 1):
            params = {"type": "release", "per_page": 100, "page": page, **({field: word} if word else {})}
            if vinyl:
                params["format"] = "Vinyl"
            for s in styles[:1]:
                params["style"] = s
            for g in genres[:1]:
                params["genre"] = g
            res = d.get("/database/search", params, cache_key=f"kwsearch:{field}:{ck}:{word.lower()}:{page}", ttl=60 * 60 * 24) or {}
            for it in res.get("results") or []:
                st = set(it.get("style") or []) | set(it.get("genre") or [])
                if it.get("id") and all(s in st for s in styles[1:] + genres[1:]):
                    items.setdefault(it["id"], {**it, "_track": field == "track"})
            if page >= ((res.get("pagination") or {}).get("pages") or 1):
                break
    ranked = sorted(items.values(), key=lambda it: -((it.get("community") or {}).get("have", 0) + 2 * (it.get("community") or {}).get("want", 0)))
    out = []
    for it in ranked[:500]:
        artist, _, title = (it.get("title") or "").partition(" - ")
        if not title:
            artist, title = "", artist
        if not db.cache_get(f"bi:{it['id']}") and not db.cache_get(f"release:{it['id']}"):
            db.cache_put(f"bi:{it['id']}", {
                "id": it["id"], "title": title, "year": int(it["year"]) if str(it.get("year") or "").isdigit() else None,
                "artists": [{"name": a.strip()} for a in artist.split(",") if a.strip()],
                "labels": [{"name": n, "catno": it.get("catno")} for n in (it.get("label") or [])[:1]],
                "styles": it.get("style") or [], "genres": it.get("genre") or [],
                "formats": [{"name": f} for f in (it.get("format") or [])[:1]], "thumb": it.get("thumb")})
        c = it.get("community") or {}
        out.append({"id": it["id"], "have": c.get("have"), "want": c.get("want"), "cover": it.get("cover_image"), "track": it["_track"]})
    db.cache_put(ck, out)
    return out


def base_ids(uid, crate, base):
    """crate: me | u:<user id on this server> | d:<any discogs username>."""
    if crate.startswith("d:"):
        c = db.cache_get(f"crate:{crate[2:].lower()}")
        if not c:
            raise HTTPException(400, f"Load {crate[2:]}'s crate first.")
        return c["ids"]
    owner = int(crate[2:]) if crate.startswith("u:") else uid
    if base == "collection":
        return [r["release_id"] for r in db.q("SELECT release_id FROM items WHERE user_id=? AND kind='collection'", (owner,))]
    if base == "want":
        return [r["release_id"] for r in db.q("SELECT release_id FROM items WHERE user_id=? AND kind='want'", (owner,))]
    if base == "both":
        return list(owned_ids(owner))
    if base == "found":
        return [r["release_id"] for r in db.q("SELECT release_id FROM found WHERE user_id=?", (owner,))]
    kind, _, val = base.partition(":")
    if kind in ("artist", "label"):
        u = user_or_404(uid)
        d = Discogs(u["token"])
        data = (d.artist_releases(int(val)) if kind == "artist" else d.label_releases(int(val))) or {}
        ids = []
        for it in data.get("releases", []):
            if it.get("role", "Main") in ("Main", None) or kind == "label":
                rid = it.get("main_release") if it.get("type") == "master" else it.get("id")
                if rid and rid not in ids:
                    ids.append(rid)
        return ids[:25]
    if kind == "folder":
        return [r["release_id"] for r in db.q(
            "SELECT release_id FROM items WHERE user_id=? AND kind='collection' AND folder_id=?", (owner, int(val)))]
    if kind == "release":
        return [int(val)]
    if kind == "keyword":
        u = user_or_404(uid)
        mode, kw = kw_parse(val)
        hits = keyword_hits(Discogs(u["token"]), kw)
        if not hits:
            raise HTTPException(400, f"Discogs has no vinyl matching “{kw}”. Try another word.")
        return [h["id"] for h in kw_order(hits, mode)][:250]
    raise HTTPException(400, f"Unknown base {base}")


@app.get("/api/users/{uid}/base")
def base_info(uid: int, crate: str = "me", base: str = "collection"):
    rels = [r for r in (rel_for(i) for i in base_ids(uid, crate, base)) if r]
    out = engine.base_stats(rels)
    # Compact per-record data so the sidebar can count live as you filter ("37 of 517").
    owner = int(crate[2:]) if crate.startswith("u:") else uid
    meta = {} if crate.startswith("d:") else {r["release_id"]: r for r in db.q(
        "SELECT release_id, folder_id, added FROM items WHERE user_id=? AND kind='collection'", (owner,))}
    out["records"] = [{
        "id": r["id"], "title": r.get("title"), "year": r.get("year"),
        "styles": (r.get("styles") or []) + (r.get("genres") or []),
        "formats": sorted(engine.rel_formats(r)),
        "artists": [{"id": a.get("id"), "name": engine._clean(a.get("name"))} for a in r.get("artists") or []],
        "labels": [{"id": l.get("id"), "name": engine._clean(l.get("name"))} for l in r.get("labels") or []],
        "folder": (meta.get(r["id"]) or {}).get("folder_id"), "added": ((meta.get(r["id"]) or {}).get("added") or "")[:10],
        "thumb": (r.get("images") or [{}])[0].get("uri150") if r.get("images") else r.get("thumb"),
    } for r in rels]
    counts = db.q1("SELECT SUM(kind='collection') c, SUM(kind='want') w FROM items WHERE user_id=?", (uid,))
    u = user_or_404(uid)
    out.update(owned=counts["c"] or 0, wanted=counts["w"] or 0, last_sync=u["last_sync"],
               value=db.cache_get(f"value:{uid}") if crate == "me" else None)
    return out


class LoadCrate(BaseModel):
    username: str


@app.post("/api/users/{uid}/crates")
def load_crate(uid: int, body: LoadCrate):
    u = user_or_404(uid)
    return run_job(lambda p: sync.load_crate(u, body.username.strip(), p))


class DigReq(BaseModel):
    crate: str = "me"
    base: str = "collection"     # collection | want | both | found | folder:<id> | release:<id>
    seed: str | None = None      # v1 compatibility
    base_label: str | None = None  # human name for the base (a record title, label or folder), for dig titles
    keep: list[str] = []
    drop: list[str] = []
    text: str = ""
    year_from: int | None = None
    year_to: int | None = None
    format: str | None = None
    folder_only: int | None = None
    folder_exclude: int | None = None
    added_since: str | None = None          # YYYY-MM-DD
    leave_out_records: list[int] = []
    leave_out_artists: list[int] = []
    leave_out_labels: list[int] = []
    skip_owned: bool = True
    skip_seen: bool = False
    new_only: bool = False
    vinyl_only: bool = False
    adventure: float = 0.4
    depth: int = 2


def narrow(uid, body, rels):
    """Folder / added-date / leave-out filters on top of engine.filter_base."""
    rels = engine.filter_base(rels, body.keep, body.drop, body.text, body.year_from, body.year_to, body.format)
    if body.crate == "me" and (body.folder_only or body.folder_exclude or body.added_since):
        meta = {r["release_id"]: r for r in db.q(
            "SELECT release_id, folder_id, added FROM items WHERE user_id=? AND kind='collection'", (uid,))}
        def ok(r):
            m = meta.get(r["id"]) or {}
            if body.folder_only and m.get("folder_id") != body.folder_only:
                return False
            if body.folder_exclude and m.get("folder_id") == body.folder_exclude:
                return False
            if body.added_since and (m.get("added") or "")[:10] < body.added_since:
                return False
            return True
        rels = [r for r in rels if ok(r)]
    lo_r, lo_a, lo_l = set(body.leave_out_records), set(body.leave_out_artists), set(body.leave_out_labels)
    return [r for r in rels if r["id"] not in lo_r
            and not any(a.get("id") in lo_a for a in r.get("artists") or [])
            and not any(l.get("id") in lo_l for l in r.get("labels") or [])]


@app.delete("/api/users/{uid}/shown")
def reset_shown(uid: int):
    db.x("DELETE FROM shown WHERE user_id=?", (uid,))
    return {"ok": True}


@app.post("/api/users/{uid}/dig")
def start_dig(uid: int, body: DigReq):
    u = user_or_404(uid)
    if body.seed:   # v1 style: "friend:<id>" or a base name
        if body.seed.startswith("friend:"):
            body.crate, body.base = "u:" + body.seed.split(":")[1], "collection"
        else:
            body.base = body.seed
    ids = base_ids(uid, body.crate, body.base)
    if not ids:
        raise HTTPException(400, "Nothing to dig from yet: sync your Discogs first (or pick another base).")

    def work(progress):
        client = Discogs(u["token"])
        rels = []
        is_kw = body.base.startswith("keyword:")
        for i, rid in enumerate(ids):
            rel = client.release(rid, fetch=len(ids) <= 40 or (is_kw and i < 25)) or rel_for(rid)
            if i % 5 == 0 and len(ids) <= 40:
                progress(0.02, f"Reading the base records {i + 1}/{len(ids)}")
            if rel:
                rels.append(rel)
            if i % 20 == 0:
                progress(0.02, "Reading the base records")
        rels = narrow(uid, body, rels)
        if not rels:
            raise ValueError("Those filters leave no records to dig from.")
        exclude = {r["release_id"] for r in db.q("SELECT release_id FROM dismissed WHERE user_id=?", (uid,))}
        if body.skip_owned:
            exclude |= owned_ids(uid) | {r["release_id"] for r in db.q("SELECT release_id FROM found WHERE user_id=?", (uid,))}
        if body.skip_seen:
            exclude |= {r["release_id"] for r in db.q("SELECT release_id FROM shown WHERE user_id=?", (uid,))}
        if body.crate != "me" or body.base.startswith(("artist:", "label:", "release:")):
            exclude |= set(ids)
        keys, own_artists, own_labels = set(), set(), set()
        for rid in owned_ids(uid):
            c = card(rid)
            if body.skip_owned:
                keys.add(engine.dedupe_key(c.get("artist"), c.get("title")))
            for a in (c.get("artist") or "").split(", "):
                own_artists.add(engine._norm(a))
            if c.get("label"):
                own_labels.add(engine._norm(c["label"]))
        out = engine.dig(client, rels, exclude, body.adventure, body.depth, progress,
                         rng=random.Random(), exclude_keys=frozenset(keys), own_artists=frozenset(own_artists),
                         own_labels=frozenset(own_labels), new_only=body.new_only, vinyl_only=body.vinyl_only)
        out["base_count"] = len(rels)
        if is_kw:
            kw_mix(uid, body, client, rels, exclude, keys, own_artists, out)
        db.xmany("INSERT OR IGNORE INTO shown VALUES (?,?)", [(uid, r["id"]) for r in out["results"]])
        out["dig_id"] = db.x("INSERT INTO digs(user_id, params, results, created_at) VALUES (?,?,?,?)",
                             (uid, body.model_dump_json(), json.dumps(out), time.time()))
        return out

    return run_job(work)


def kw_mix(uid, body, client, rels, exclude, keys, own_artists, out):
    """Keyword dig: the matches themselves (most collected first) plus the deep-dive finds that also match."""
    mode, kw = kw_parse(body.base.split(":", 1)[1])
    toks = kw_tokens(" ".join(kw_terms(kw)[0]))
    info = {h["id"]: h for h in keyword_hits(client, kw)}
    chip = {"t": f"Matches “{kw}”", "k": "kw", "c": "kw", "name": kw}
    seen = {r["id"] for r in out["results"]}
    for r in out["results"]:
        text = f"{r.get('title') or ''} {' '.join(t.get('title', '') for t in r.get('tracklist') or [])}".lower()
        if r["id"] in info or (toks and any(t in text for t in toks)):
            r["score"] = min(100, r["score"] + 25)
            r["chips"] = [chip] + (r.get("chips") or [])[:2]
    added, n = 0, max(len(rels), 1)
    for i, r in enumerate(rels):     # rels come in the order you asked for (popular, mix or deep cuts)
        if added >= 40 or r["id"] in exclude or r["id"] in seen:
            continue
        artist = ", ".join(engine._clean(a.get("name")) for a in r.get("artists") or [])
        if body.skip_owned and engine.dedupe_key(artist, r.get("title")) in keys:
            continue
        if body.vinyl_only and "Vinyl" not in engine.rel_formats(r):
            continue
        s = engine.summarize(r) if r.get("tracklist") is not None else {
            "id": r["id"], "title": r.get("title"), "artist": artist, "year": r.get("year"),
            "label": engine._clean((r.get("labels") or [{}])[0].get("name")), "catno": (r.get("labels") or [{}])[0].get("catno"),
            "thumb": r.get("thumb"), "cover": (info.get(r["id"]) or {}).get("cover"), "styles": r.get("styles") or [],
            "genres": r.get("genres") or [], "format": ", ".join(sorted(engine.rel_formats(r))), "tracklist": None, "videos": None,
            "artists": r.get("artists") or [], "labels": r.get("labels") or [], "lean": True,
            "uri": f"https://www.discogs.com/release/{r['id']}"}
        h = info.get(r["id"]) or {}
        s.update(have=s.get("have") or h.get("have"), want=s.get("want") or h.get("want"),
                 score=max(1, round(95 - 45 * i / n)), chips=[chip], reasons=[f"matches “{kw}”"],
                 new_artist=bool(artist) and not any(engine._norm(a) in own_artists for a in artist.split(", ")))
        out["results"].append(s)
        seen.add(r["id"]); added += 1
    out["results"].sort(key=lambda r: -r["score"])
    out.setdefault("stats", {})["keyword_matches"] = added


class Enrich(BaseModel):
    ids: list[int]
    dig_id: int | None = None


@app.post("/api/users/{uid}/enrich")
def enrich(uid: int, body: Enrich):
    """'Load ratings & prices': fetch full details for lean results."""
    u = user_or_404(uid)

    def work(progress):
        d = Discogs(u["token"])
        out = {}
        for i, rid in enumerate(body.ids):
            progress(i / max(len(body.ids), 1), f"Loading details {i + 1}/{len(body.ids)}")
            rel = d.release(rid)
            if rel:
                out[rid] = engine.summarize(rel)
        if body.dig_id:   # save back so past digs keep the details
            row = db.q1("SELECT results FROM digs WHERE id=?", (body.dig_id,))
            if row:
                saved = json.loads(row["results"])
                for r in saved.get("results", []):
                    if r["id"] in out:
                        r.update({k: v for k, v in out[r["id"]].items() if v not in (None, [], "")}, lean=False)
                db.x("UPDATE digs SET results=? WHERE id=?", (json.dumps(saved), body.dig_id))
        progress(1.0, f"Loaded {len(out)} records")
        return out

    return run_job(work)


def dig_summary(r):
    out = json.loads(r["results"])
    res, prof, st = out.get("results", []), out.get("profile") or {}, out.get("stats") or {}
    return {"id": r["id"], "name": r["name"], "params": json.loads(r["params"]), "created_at": r["created_at"],
            "count": len(res), "new_artists": st.get("new_artists", sum(1 for x in res if x.get("new_artist"))),
            "base_count": out.get("base_count") or prof.get("records"),
            "top_labels": [x["name"] for x in (prof.get("labels") or [])[:3]],
            "top_styles": [x["name"] for x in (prof.get("styles") or [])[:3]],
            "covers": [x.get("thumb") for x in res if x.get("thumb")][:4]}


@app.get("/api/users/{uid}/digs")
def recent_digs(uid: int, limit: int = 40):
    rows = db.q("SELECT * FROM digs WHERE user_id=? ORDER BY (name IS NULL), id DESC LIMIT ?", (uid, limit))
    return [dig_summary(r) for r in rows]


class DigPatch(BaseModel):
    name: str | None = None


@app.patch("/api/digs/{did}")
def rename_dig(did: int, body: DigPatch):
    if not db.q1("SELECT 1 FROM digs WHERE id=?", (did,)):
        raise HTTPException(404, "That dig was deleted")
    db.x("UPDATE digs SET name=? WHERE id=?", ((body.name or "").strip() or None, did))
    return dig_summary(db.q1("SELECT * FROM digs WHERE id=?", (did,)))


@app.delete("/api/digs/{did}")
def delete_dig(did: int):
    db.x("DELETE FROM digs WHERE id=?", (did,))
    return {"ok": True}


@app.get("/api/digs/{did}")
def get_dig(did: int):
    r = db.q1("SELECT * FROM digs WHERE id=?", (did,))
    if not r:
        raise HTTPException(404)
    out = json.loads(r["results"])
    out["params"] = json.loads(r["params"])
    out["name"] = r["name"]
    out["dig_id"] = did
    out["created_at"] = r["created_at"]
    return out


# ---------------------------------------------------------------- want / found / dismiss
@app.post("/api/users/{uid}/want/{rid}")
def add_want(uid: int, rid: int):
    u = user_or_404(uid)
    d = Discogs(u["token"])
    d.add_want(u["username"], rid)
    d.release(rid)   # cache it so Found shows the right pressing
    db.x("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?)", (uid, rid, "want", None, time.strftime("%Y-%m-%dT%H:%M:%S")))
    db.x("INSERT OR IGNORE INTO found(user_id, release_id, status, created_at, summary) VALUES (?,?,?,?,?)",
         (uid, rid, "wanted", time.time(), json.dumps(card(rid))))
    return {"ok": True}


@app.delete("/api/users/{uid}/want/{rid}")
def remove_want(uid: int, rid: int):
    u = user_or_404(uid)
    Discogs(u["token"]).remove_want(u["username"], rid)
    db.x("DELETE FROM items WHERE user_id=? AND release_id=? AND kind='want'", (uid, rid))
    db.x("DELETE FROM found WHERE user_id=? AND release_id=? AND status='wanted'", (uid, rid))
    return {"ok": True}


@app.post("/api/users/{uid}/collection/{rid}")
def add_to_collection(uid: int, rid: int):
    """Add this exact pressing to your real Discogs collection. Never adds a second copy."""
    u = user_or_404(uid)
    if db.q1("SELECT 1 FROM items WHERE user_id=? AND release_id=? AND kind='collection'", (uid, rid)):
        return {"ok": True, "already": True, "instance_id": None}
    d = Discogs(u["token"])
    if not d.release(rid):     # also caches the tracklist
        raise HTTPException(404, "Discogs has no release with that number.")
    instance = d.add_to_collection(u["username"], rid)
    db.x("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?)", (uid, rid, "collection", 1, time.strftime("%Y-%m-%dT%H:%M:%S")))
    return {"ok": True, "already": False, "instance_id": instance}


@app.delete("/api/users/{uid}/collection/{rid}")
def undo_add_to_collection(uid: int, rid: int, instance: int):
    """Take back a copy that was just added (it needs that copy's instance id)."""
    u = user_or_404(uid)
    Discogs(u["token"]).remove_from_collection(u["username"], rid, instance)
    db.x("DELETE FROM items WHERE user_id=? AND release_id=? AND kind='collection'", (uid, rid))
    return {"ok": True}


@app.post("/api/users/{uid}/dismiss/{rid}")
def dismiss(uid: int, rid: int):
    db.x("INSERT OR IGNORE INTO dismissed VALUES (?,?)", (uid, rid))
    return {"ok": True}


class FoundStatus(BaseModel):
    status: str   # wanted | bought | heard (spotted by the deck trainer, not on the wantlist)


@app.post("/api/users/{uid}/found/{rid}")
def set_found(uid: int, rid: int, body: FoundStatus):
    db.x("INSERT INTO found(user_id, release_id, status, created_at, summary) VALUES (?,?,?,?,?) "
         "ON CONFLICT(user_id, release_id) DO UPDATE SET status=excluded.status",
         (uid, rid, body.status, time.time(), json.dumps(card(rid))))
    return {"ok": True}


@app.delete("/api/users/{uid}/found/{rid}")
def remove_found(uid: int, rid: int):
    """Only for records you heard: wanted ones leave with the wantlist heart."""
    db.x("DELETE FROM found WHERE user_id=? AND release_id=? AND status='heard'", (uid, rid))
    return {"ok": True}


@app.get("/api/users/{uid}/found")
def get_found(uid: int):
    rows = db.q("SELECT * FROM found WHERE user_id=? ORDER BY created_at DESC", (uid,))
    return [{**json.loads(r["summary"] or "{}"), "id": r["release_id"], "status": r["status"],
             "found_at": r["created_at"]} for r in rows]


# ---------------------------------------------------------------- search
def _split_title(t):
    a, sep, b = (t or "").partition(" - ")
    return (engine._clean(a), b) if sep else ("", t)


@app.get("/api/users/{uid}/search")
def search(uid: int, q: str, type: str = "release", page: int = 1):
    """Discogs database search. type: release | artist | label."""
    u = user_or_404(uid)
    q = q.strip()
    if not q:
        return {"results": [], "pages": 0}
    data = Discogs(u["token"]).search(q, type, page)
    mine = {r["release_id"]: r["kind"] for r in db.q("SELECT release_id, kind FROM items WHERE user_id=?", (uid,))}
    out, seen_masters = [], set()
    for r in data.get("results", []):
        if type in ("artist", "label"):
            out.append({"kind": type, "id": r.get("id"), "name": engine._clean(r.get("title")),
                        "thumb": r.get("thumb") or r.get("cover_image")})
            continue
        if r.get("master_id") and r["master_id"] in seen_masters:
            continue     # one card per record; the pressing picker shows the rest
        if r.get("master_id"):
            seen_masters.add(r["master_id"])
        artist, title = _split_title(r.get("title"))
        comm = r.get("community") or {}
        out.append({"kind": "release", "id": r.get("id"), "title": title, "artist": artist, "year": r.get("year"),
                    "label": engine._clean((r.get("label") or [""])[0]), "catno": r.get("catno"),
                    "format": ", ".join((r.get("format") or [])[:3]), "styles": r.get("style") or [],
                    "country": r.get("country"), "thumb": r.get("thumb"), "cover": r.get("cover_image"),
                    "have": comm.get("have"), "want": comm.get("want"), "master_id": r.get("master_id"),
                    "uri": f"https://www.discogs.com/release/{r.get('id')}", "mine": mine.get(r.get("id")),
                    "tracklist": None, "lean": True})
    pg = data.get("pagination", {})
    return {"results": out, "page": pg.get("page", page), "pages": pg.get("pages", 1), "total": pg.get("items", len(out))}


@app.get("/api/users/{uid}/resolve")
def resolve(uid: int, kind: str, name: str):
    """Find a Discogs artist/label id from a name (for names we only know as text)."""
    if kind not in ("artist", "label"):
        raise HTTPException(400)
    u = user_or_404(uid)
    res = Discogs(u["token"]).search(name, kind, 1, 10).get("results", [])
    if not res:
        raise HTTPException(404, f"No {kind} called {name} on Discogs")
    n = engine._norm(name)
    best = next((r for r in res if engine._norm(r.get("title")) == n), res[0])
    return {"id": best.get("id"), "name": engine._clean(best.get("title"))}


def _havewant(it):
    c = (it.get("stats") or {}).get("community") or {}
    return {"have": c.get("in_collection") or 0, "want": c.get("in_wantlist") or 0} if c else {}


@app.get("/api/users/{uid}/{kind}/{eid}/discography")
def discography(uid: int, kind: str, eid: int, page: int = 1):
    if kind not in ("artist", "label"):
        raise HTTPException(404)
    u = user_or_404(uid)
    d = Discogs(u["token"])
    info = d.entity(kind, eid) or {}
    data = (d.artist_releases(eid, page) if kind == "artist" else d.label_releases(eid, page)) or {}
    mine = {r["release_id"]: r["kind"] for r in db.q("SELECT release_id, kind FROM items WHERE user_id=?", (uid,))}
    items, seen = [], set()
    for it in data.get("releases", []):
        if it.get("role") == "UnofficialRelease":
            continue
        rid = it.get("main_release") if it.get("type") == "master" else it.get("id")
        if not rid or rid in seen:
            continue
        seen.add(rid)
        items.append({"kind": "release", "id": rid, "title": it.get("title"), "artist": engine._clean(it.get("artist")),
                      "year": it.get("year") or None, "label": engine._clean(it.get("label")) or (info.get("name") if kind == "label" else ""),
                      "catno": it.get("catno"), "format": it.get("format"), "role": it.get("role"),
                      "thumb": it.get("thumb"), "uri": f"https://www.discogs.com/release/{rid}", "mine": mine.get(rid),
                      **_havewant(it),
                      "tracklist": None, "lean": True})
    imgs = info.get("images") or []
    return {"kind": kind, "id": eid, "name": engine._clean(info.get("name")) or f"{kind} {eid}",
            "profile": (info.get("profile") or "")[:600], "image": imgs[0].get("uri150") if imgs else None,
            "items": items, "page": data.get("pagination", {}).get("page", page),
            "pages": data.get("pagination", {}).get("pages", 1)}


@app.get("/api/users/{uid}/search/local")
def search_local(uid: int, q: str):
    """Your own stuff: collection, wantlist, found, digital crate, sets, tracks."""
    q = q.lower().strip()
    if not q:
        return {}
    hit = lambda r: q in " ".join(str(r.get(k) or "") for k in ("artist", "title", "label", "catno", "track_title")).lower()
    return {
        "collection": [r for r in library(uid, "collection") if hit(r)][:60],
        "want": [r for r in library(uid, "want") if hit(r)][:60],
        "found": [r for r in get_found(uid) if hit(r)][:60],
        "digital": [r for r in digital_list(uid) if hit(r)][:60],
        "sets": [s for s in list_sets(uid) if q in (s["name"] or "").lower()],
        "tracks": tracks(uid, "collection", q, 60)["tracks"],
    }


# ---------------------------------------------------------------- BPM & key (shared, sourced, undoable)
def track_info(rid, pos):
    c = card(rid)
    t = next((t for t in c.get("tracklist") or [] if t["position"] == pos), None)
    return c, t


@app.get("/api/meta/{rid}")
def get_meta(rid: int, pos: str):
    m = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
    names = {u["id"]: u["name"] for u in db.q("SELECT id, name FROM users")}
    hist = db.q("SELECT * FROM meta_log WHERE release_id=? AND position=? ORDER BY id DESC LIMIT 20", (rid, pos))
    c, t = track_info(rid, pos)
    return {**meta_public(m), "updated_by": names.get(m["updated_by"]) if m else None,
            "updated_at": m["updated_at"] if m else None,
            "track": {"position": pos, "title": (t or {}).get("title"), "artist": (t or {}).get("artist") or c.get("artist"),
                      "record": c.get("title"), "video": (t or {}).get("video")},
            "history": [{"id": h["id"], "who": names.get(h["user_id"], "analysis"), "at": h["created_at"],
                         "undone": bool(h["undone"]), "before": json.loads(h["before"]), "after": json.loads(h["after"])}
                        for h in hist]}


class MetaEdit(BaseModel):
    bpm: str | None = None        # "" clears
    key: str | None = None        # Camelot, "" clears
    confirm: bool = False         # confirm the analyzed values as they are
    confirm_bpm: bool = False     # confirm just the BPM
    deck: bool = False            # this BPM was measured on a turntable: confirms it, leaves the key alone


@app.post("/api/users/{uid}/meta/{rid}")
def edit_meta(uid: int, rid: int, pos: str, body: MetaEdit):
    user_or_404(uid)
    cur = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
    vals = {}
    if body.deck and (body.bpm or "").strip():
        return set_meta(rid, pos, uid, bpm=body.bpm.strip(), bpm_src="deck", bpm_ok=1, alt_bpm=None)
    if body.bpm is not None and body.bpm != (cur["bpm"] if cur else None):
        b = body.bpm.strip()
        vals.update(bpm=b or None, bpm_src="manual" if b else None, bpm_ok=1 if b else 0, alt_bpm=None)
    if body.key is not None and body.key != (cur["mkey"] if cur else None):
        k = body.key.strip().upper()
        vals.update(mkey=k or None, key_src="manual" if k else None, key_ok=1 if k else 0, key_name=None)
    if body.confirm_bpm and cur and cur["bpm"] and "bpm" not in vals:
        vals.update(bpm_ok=1, alt_bpm=None)
    if body.confirm:
        if (vals.get("bpm") if "bpm" in vals else cur and cur["bpm"]):
            vals["bpm_ok"] = 1
        if (vals.get("mkey") if "mkey" in vals else cur and cur["mkey"]):
            vals["key_ok"] = 1
    return set_meta(rid, pos, uid, **vals) or meta_public(cur)


@app.post("/api/meta/undo/{log_id}")
def undo_meta(log_id: int):
    h = db.q1("SELECT * FROM meta_log WHERE id=?", (log_id,))
    if not h or h["undone"]:
        raise HTTPException(404, "Nothing to undo")
    out = set_meta(h["release_id"], h["position"], h["user_id"], **json.loads(h["before"]))
    db.x("UPDATE meta_log SET undone=1 WHERE id=?", (log_id,))
    return out


def notes_bpms(rid):
    """{position: BPM} people typed on this record's Discogs page, from the details already saved here."""
    from . import notes_bpm
    rel = db.cache_get(f"release:{rid}")
    return notes_bpm.find(rel) if rel else {}


def fill_from_notes(rid, only=None):
    """Use Discogs' BPM for tracks that have none. Unconfirmed, like any other BPM a person here hasn't checked. Returns the positions filled."""
    did = []
    for pos, bpm in notes_bpms(rid).items():
        cur = db.q1("SELECT bpm FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
        if (only is None or pos == only) and not (cur and cur["bpm"]):
            set_meta(rid, pos, None, bpm=f"{bpm:g}", bpm_src="notes", bpm_ok=0, alt_bpm=None, src_title="Written on the Discogs page",
                     src_url=f"https://www.discogs.com/release/{rid}")
            did.append(pos)
    return did


@app.post("/api/users/{uid}/discogs-bpms")
def discogs_bpms(uid: int):
    """Check every record in the collection for BPMs written on Discogs. Nothing is downloaded."""
    from . import notes_bpm
    user_or_404(uid)
    out = {"records": 0, "mention": 0, "tracks": 0, "filled": 0, "agree": 0, "differ": 0, "not_loaded": 0}
    for r in db.q("SELECT DISTINCT release_id FROM items WHERE user_id=? AND kind='collection'", (uid,)):
        rid = r["release_id"]
        rel = db.cache_get(f"release:{rid}")
        out["records"] += 1
        if not rel:
            out["not_loaded"] += 1
            continue
        out["mention"] += notes_bpm.mentions(rel)
        got = notes_bpm.find(rel)
        out["tracks"] += len(got)
        did = fill_from_notes(rid)
        out["filled"] += len(did)
        for pos, bpm in got.items():
            cur = db.q1("SELECT bpm FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
            if pos not in did and cur and cur["bpm"]:
                try:
                    out["agree" if abs(float(cur["bpm"]) / bpm - 1) <= 0.02 else "differ"] += 1
                except ValueError:
                    pass
    return out


class AnalyzeReq(BaseModel):
    allow_youtube: bool = True
    overwrite: bool = False      # replace values a person confirmed


def _analyze_one(uid, rid, pos, allow_youtube, overwrite, progress=lambda m: None, keep=False, by_hand=False):
    """keep: only fill in what's missing, leaving even unconfirmed values alone.
    by_hand: you asked for this track, so if its BPM came from ReccoBeats, listen to the audio for a second opinion."""
    from . import analyze
    c, t = track_info(rid, pos)
    if not t:
        raise ValueError("No tracklist for this record yet. Open it once so its details load.")
    artist = t.get("artist") or c.get("artist") or ""
    noted = fill_from_notes(rid, only=pos)          # somebody wrote it on Discogs: that leaves just the key
    cur = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
    from_notes = lambda k=None: {"bpm": float(cur["bpm"]), "source": "notes", "key": None, "key_name": None, "key_conf": None, **(k or {})}
    key_only = bool(cur and cur["bpm"] and not cur["mkey"] and not overwrite)      # it has a BPM: leave that be and go find the key
    look = lambda **k: analyze.analyze_track(artist, t["title"], t.get("video"), allow_youtube, progress, length=t.get("duration"), **k)
    try:
        res = look(listen=bool(by_hand and cur and cur["bpm_src"] in ("recco", "notes") and not key_only), need_key=key_only)
    except Exception:
        if not noted:
            raise
        return {"analysis": from_notes(), "meta": meta_public(cur), "key_only": False}
    keyed = res
    if not res.get("key") and not (cur and cur["mkey"]):       # looked up with a BPM but no key: listen for that
        try:
            keyed = look(listen=True, need_key=True)
        except Exception:                                      # the BPM is still worth having
            pass
    if key_only and not keyed.get("key"):
        if noted:
            return {"analysis": from_notes(), "meta": meta_public(cur), "key_only": False}
        raise ValueError("Couldn't work out the key.")
    keep = keep or key_only
    cur = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
    vals = {"src_title": res["source_title"], "src_url": res["source_url"]}
    has = lambda col, ok: cur and (cur[ok] or (keep and cur[col]))
    if overwrite or not has("bpm", "bpm_ok"):
        vals.update(bpm=f'{res["bpm"]:g}', bpm_src=res["source"], bpm_ok=0,
                    alt_bpm=f'{res["alt_bpm"]:g}' if res["alt_bpm"] else None)
    if keyed.get("key") and (overwrite or not has("mkey", "key_ok")):
        vals.update(mkey=keyed["key"], key_src=keyed["source"], key_ok=0, key_name=keyed["key_name"])
    if key_only and cur["bpm_src"] == "notes":
        vals.pop("src_title"), vals.pop("src_url")            # keep pointing at the Discogs page the BPM came from
    meta = set_meta(rid, pos, None, **vals)
    if noted:
        return {"analysis": from_notes({k: keyed.get(k) for k in ("key", "key_name", "key_conf")}), "meta": meta, "key_only": False}
    return {"analysis": {**res, "key": keyed.get("key"), "key_name": keyed.get("key_name"), "key_conf": keyed.get("key_conf")}, "meta": meta, "key_only": key_only}


@app.post("/api/users/{uid}/meta/{rid}/analyze")
def analyze_meta(uid: int, rid: int, pos: str, body: AnalyzeReq):
    user_or_404(uid)
    return run_job(lambda p: _analyze_one(uid, rid, pos, body.allow_youtube, body.overwrite,
                                          lambda m: p(0.5, m), by_hand=True))


# ---- scan a whole collection (ReccoBeats, then Apple previews), gently, in the background
SCAN = {"job": None, "stop": False, "uid": None}
SCAN_LOCK = threading.Lock()
RECCO_GAP = 0.6       # neither ReccoBeats nor Deezer needs a key, so keep it light
RECCO_WAITS = (3, 10, 30)
APPLE_GAP = 3.2       # seconds between searches: Apple allows about 20 a minute
APPLE_WAITS = (4, 8, 20, 60, 120, 300)   # after a refusal; they often come singly, so start short


def scan_todo(uid, keys=False):
    """Tracks still without a BPM or key (keys: only those with a BPM and no key) and not already known to be missing everywhere. Whole records together, in a
    fixed shuffled order, so a small trial is a fair sample of the collection."""
    have = {(m["release_id"], m["position"]) for m in db.q("SELECT release_id, position FROM track_meta WHERE bpm IS NOT NULL AND mkey IS NOT NULL")}
    no_key = {(m["release_id"], m["position"]) for m in db.q("SELECT release_id, position FROM track_meta WHERE bpm IS NOT NULL AND mkey IS NULL")}
    miss = {(m["release_id"], m["position"]) for m in db.q("SELECT release_id, position FROM scan_miss WHERE recco=1")}
    rows = {}
    for t in tracks(uid, "collection", "", 10 ** 9)["tracks"]:
        k = (t["release_id"], t["position"])
        if t["position"] and t["title"] and k not in have and k not in miss and (k in no_key or not keys):
            rows.setdefault(t["release_id"], []).append((t["position"], t["artist"] or "", t["title"], t.get("duration") or "", k in no_key))
    return sorted(rows.items(), key=lambda r: (r[0] * 2654435761) % 2 ** 32)


@app.get("/api/users/{uid}/scan")
def scan_status(uid: int):
    user_or_404(uid)
    ts = [t for t in tracks(uid, "collection", "", 10 ** 9)["tracks"] if t["position"]]
    checked = {"recco": [], "apple": [], "notes": []}      # scanned BPMs you've since played on the turntable: were they right?
    for h in db.q("SELECT before, after FROM meta_log WHERE undone=0 AND after LIKE '%\"bpm_src\": \"deck\"%'"):
        a, b = json.loads(h["before"]), json.loads(h["after"])
        if a.get("bpm_src") in checked and a.get("bpm") and b.get("bpm"):
            checked[a["bpm_src"]].append(abs(float(a["bpm"]) - float(b["bpm"])) <= 1)
    todo = scan_todo(uid)
    running = SCAN["job"] and SCAN["job"]["status"] == "running"
    return {"job": SCAN["job"]["id"] if running else None, "mine": SCAN["uid"] == uid, "tracks": len(ts),
            "confirmed": sum(1 for t in ts if t["bpm"] and t["bpm_ok"]), "unconfirmed": sum(1 for t in ts if t["bpm"] and not t["bpm_ok"]),
            "left": sum(len(v) for _, v in todo), "left_records": len(todo),
            "checked": sum(len(v) for v in checked.values()), "close": sum(sum(v) for v in checked.values()),
            "by_source": {k: {"checked": len(v), "close": sum(v)} for k, v in checked.items()}}


class ScanReq(BaseModel):
    records: int | None = None    # how many records to try; None = all of them
    keys: bool = False            # only tracks that have a BPM and no key
    retry: bool = False           # look again for tracks nobody had last time


@app.post("/api/users/{uid}/scan")
def start_scan(uid: int, body: ScanReq):
    user_or_404(uid)
    from . import analyze

    class Stopped(Exception):
        pass

    def pause(seconds):
        until = time.time() + seconds
        while time.time() < until:
            if SCAN["stop"]:
                raise Stopped("You stopped it.")
            time.sleep(min(0.2, seconds))
        if SCAN["stop"]:
            raise Stopped("You stopped it.")

    def work(progress):
        if body.retry:
            db.x("DELETE FROM scan_miss WHERE release_id IN (SELECT release_id FROM items WHERE user_id=? AND kind='collection')", (uid,))
        if not body.keys and not body.records:
            for r in db.q("SELECT DISTINCT release_id FROM items WHERE user_id=? AND kind='collection'", (uid,)):
                fill_from_notes(r["release_id"])             # free, so it goes first
        flat = [(rid, *t) for rid, ts in scan_todo(uid, body.keys)[:body.records] for t in ts]
        out = {"looked": 0, "found": 0, "recco": 0, "apple": 0, "missing": 0, "failed": 0, "stopped": None, "recco_off": False}
        last = {"recco": 0.0, "apple": 0.0}
        seen, bad, began = {}, 0, time.time()      # seen: the same track on another pressing isn't looked up twice
        where = ""

        def ask(who, gap, waits, call):
            """One polite request: keeps its distance, and waits longer each time it's refused."""
            for n, wait in enumerate((*waits, None)):
                pause(max(0, gap - (time.time() - last[who])))
                last[who] = time.time()
                try:
                    return call()
                except (analyze.LookupBusy, analyze.AppleBusy, httpx.HTTPError, ValueError) as e:
                    if wait is None:
                        raise
                    wait = max(wait, min(getattr(e, "wait", None) or 0, 120))
                    if wait >= 20:
                        progress(out["looked"] / len(flat), f"{where} · asked to take a break. Trying again in {wait} seconds")
                    pause(wait)

        def look(artist, title, length, key_only):
            res = None
            if not out["recco_off"]:
                try:
                    res = ask("recco", RECCO_GAP, RECCO_WAITS, lambda: analyze.find_recco(artist, title, length))
                    if res and res.get("key"):
                        return res
                except analyze.LookupBusy:
                    out["recco_off"] = True         # carry on with Apple; these get another look next time
            try:
                ap = ask("apple", APPLE_GAP, APPLE_WAITS, lambda: analyze.find_apple_strict(artist, title))
            except (analyze.AppleBusy, httpx.HTTPError, ValueError) as e:
                raise Stopped("Apple stopped answering. Run it again later and it picks up from here.") from e
            heard = analyze.analyze_apple(ap) if ap else None
            if not res:
                return heard
            if heard and heard.get("key"):        # looked up with a BPM but no key: take the key from the audio
                return {**res, "key": heard["key"], "key_name": heard["key_name"], "key_source": "apple"}
            return None if key_only else res

        try:
            for n, (rid, pos, artist, title, length, key_only) in enumerate(flat):
                each = (time.time() - began) / n if n >= 10 else 3
                where = f"{n + 1} of {len(flat)}"
                progress(n / len(flat), f"{where} · {artist} – {title} · about {max(1, round((len(flat) - n) * each / 60))} min left")
                same = (artist.lower(), title.lower(), length, key_only)
                try:
                    if same not in seen:
                        seen[same] = look(artist, title, length, key_only)
                    res, bad = seen[same], 0
                except Stopped:
                    raise
                except Exception as e:  # one bad preview shouldn't stop the scan, but a broken setup should
                    traceback.print_exc()
                    out["looked"], out["failed"], bad = out["looked"] + 1, out["failed"] + 1, bad + 1
                    if bad >= 8:
                        raise ValueError(f"Stopped after 8 failures in a row: {e}") from e
                    continue
                out["looked"] += 1
                if not res:
                    db.x("INSERT OR REPLACE INTO scan_miss(release_id, position, at, recco) VALUES (?,?,?,?)",
                         (rid, pos, time.time(), 0 if out["recco_off"] else 1))
                    out["missing"] += 1
                    continue
                cur = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, pos))
                src, vals = res["source"], {}
                if not (cur and cur["bpm"]):      # only fill gaps: someone may have been here meanwhile
                    vals.update(bpm=f'{res["bpm"]:g}', bpm_src=src, bpm_ok=0, alt_bpm=f'{res["alt_bpm"]:g}' if res["alt_bpm"] else None)
                if res.get("key") and not (cur and cur["mkey"]):
                    vals.update(mkey=res["key"], key_src=res.get("key_source", src), key_ok=0, key_name=res["key_name"])
                    src = src if "bpm" in vals else vals["key_src"]
                if not vals:
                    continue
                vals.update(src_title=res["source_title"], src_url=res["source_url"])
                set_meta(rid, pos, None, **vals)
                out["found"] += 1
                out[src] += 1
        except Stopped as e:
            out["stopped"] = str(e)
            return out
        progress(1.0, f"Found {out['found']} of {len(flat)}")
        return out

    with SCAN_LOCK:
        if SCAN["job"] and SCAN["job"]["status"] == "running":
            raise HTTPException(409, "A scan is already running on this Record Hole.")
        SCAN.update(stop=False, uid=uid)
        SCAN["job"] = run_job(work)
    return SCAN["job"]


@app.post("/api/users/{uid}/scan/stop")
def stop_scan(uid: int):
    user_or_404(uid)
    SCAN["stop"] = True
    return {"ok": True}


@app.post("/api/sets/{sid}/analyze")
def analyze_set(sid: int, body: AnalyzeReq):
    s = get_set(sid)

    def work(progress):
        todo = [i for i in s["items"] if i["track_position"] and not (i.get("bpm") and i.get("key"))]
        done, failed = 0, []
        for n, it in enumerate(todo):
            label = f'{it["artist"]} – {it["track_title"] or it["title"]}'
            progress(n / max(len(todo), 1), f"{n + 1}/{len(todo)} · {label}")
            try:
                _analyze_one(s["user_id"], it["id"], it["track_position"], body.allow_youtube, False, keep=True)
                done += 1
            except Exception as e:  # keep going: one bad track shouldn't stop the set
                failed.append({"id": it["id"], "label": label, "error": str(e)[:160]})
        skipped = sum(1 for i in s["items"] if not i["track_position"])
        progress(1.0, f"Analyzed {done} of {len(todo)} tracks")
        return {"analyzed": done, "failed": failed, "skipped_no_track": skipped}

    return run_job(work)


# ---------------------------------------------------------------- printed labels
LABEL_DEFAULTS = {"w": 4.0, "h": 2.0, "qr": True, "sideways": False, "printer": "", "x": -0.12, "y": 0.05}      # x, y: measured on a GX420d


class LabelCfg(BaseModel):
    w: float = Field(4.0, ge=1, le=8)
    h: float = Field(2.0, ge=1, le=8)
    qr: bool = True
    sideways: bool = False
    printer: str = ""
    x: float = Field(0, ge=-0.5, le=0.5)        # inches to move the print, as it leaves the printer: right, down
    y: float = Field(0, ge=-0.5, le=0.5)


class LabelPrint(LabelCfg):
    keys: str = "camelot"
    copies: int = Field(1, ge=1, le=20)


@app.get("/api/users/{uid}/label-cfg")
def label_cfg(uid: int):
    user_or_404(uid)
    row = db.q1("SELECT value FROM user_prefs WHERE user_id=? AND key='label'", (uid,))
    return {**LABEL_DEFAULTS, **(json.loads(row["value"]) if row else {})}


@app.put("/api/users/{uid}/label-cfg")
def save_label_cfg(uid: int, body: LabelCfg):
    user_or_404(uid)
    db.x("INSERT OR REPLACE INTO user_prefs(user_id, key, value) VALUES (?, 'label', ?)", (uid, body.model_dump_json()))
    return body


def draw_label(uid, rid, w, h, qr, keys):
    from . import labels
    try:
        return labels.render(release(uid, rid), w, h, qr, keys)
    except labels.LabelError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/users/{uid}/release/{rid}/label.{kind}")
def label_file(uid: int, rid: int, kind: str, w: float = Query(4, ge=1, le=8), h: float = Query(2, ge=1, le=8), qr: bool = True,
               sideways: bool = False, keys: str = "camelot"):
    """png: how it reads. pdf: one page at the label's exact size, for printing from a computer. zpl: for the Zebra itself."""
    from . import labels
    if kind not in ("png", "pdf", "zpl"):
        raise HTTPException(404)
    im = draw_label(uid, rid, w, h, qr, keys)
    if kind == "png":
        return Response(labels.png(im), media_type="image/png", headers={"Cache-Control": "no-store"})
    try:
        im = labels.for_printer(im, sideways)
    except labels.LabelError as e:
        raise HTTPException(400, str(e)) from e
    if kind == "pdf":
        return Response(labels.pdf(im), media_type="application/pdf",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f'inline; filename="label-{rid}.pdf"'})
    return Response(labels.zpl(im), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="label-{rid}.zpl"'})


@app.post("/api/printer/line-up")
def line_up_labels(body: LabelCfg):
    """For a new roll: set the label size and find the gaps."""
    from . import labels
    try:
        labels.send(body.printer, labels.line_up(body.w, body.h, body.sideways))
    except labels.LabelError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@app.post("/api/users/{uid}/release/{rid}/label/print")
def print_label(uid: int, rid: int, body: LabelPrint):
    from . import labels
    im = draw_label(uid, rid, body.w, body.h, body.qr, body.keys)
    try:
        labels.send(body.printer, labels.zpl(labels.nudge(labels.for_printer(im, body.sideways), body.x, body.y), body.copies))
    except labels.LabelError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@app.post("/api/users/{uid}/release/{rid}/analyze")
def analyze_release(uid: int, rid: int, body: AnalyzeReq):
    """Find BPM and key for every track on a record that's missing either. Never replaces a value that's there."""
    rec = release(uid, rid)

    def work(progress):
        todo = [t for t in rec.get("tracklist") or [] if t.get("position") and t.get("title") and not (t.get("bpm") and t.get("key"))]
        found, failed = 0, []
        for n, t in enumerate(todo):
            progress(n / len(todo), f"{n + 1} of {len(todo)} · {t['title']}")
            try:
                _analyze_one(uid, rid, t["position"], body.allow_youtube, False, keep=True)
                found += 1
            except Exception as e:  # one track that can't be found shouldn't stop the record
                failed.append({"position": t["position"], "title": t["title"], "error": str(e)[:160]})
        progress(1.0, f"Found {found} of {len(todo)}")
        return {"found": found, "failed": failed}

    return run_job(work)


# ---------------------------------------------------------------- pressings
def _year(v):
    m = str(v or "")[:4]
    return int(m) if m.isdigit() and m != "0000" else None


@app.get("/api/users/{uid}/release/{rid}/pressings")
def pressings(uid: int, rid: int):
    """Every pressing of this record (Discogs 'master' versions), earliest vinyl suggested."""
    u = user_or_404(uid)
    d = Discogs(u["token"])
    rel = d.release(rid)
    if not rel:
        raise HTTPException(404)
    mine = {r["release_id"]: r["kind"] for r in db.q("SELECT release_id, kind FROM items WHERE user_id=?", (uid,))}
    if rel.get("master_id"):
        vs = d.master_versions(rel["master_id"])
        rows = []
        for v in vs:
            comm = (v.get("stats") or {}).get("community") or {}
            rows.append({"id": v.get("id"), "year": _year(v.get("released")), "country": v.get("country"),
                         "label": engine._clean(v.get("label")), "catno": v.get("catno"),
                         "format": v.get("format"), "major": v.get("major_formats") or [],
                         "have": comm.get("in_collection"), "want": comm.get("in_wantlist"),
                         "thumb": v.get("thumb")})
    else:
        s1 = engine.summarize(rel)
        rows = [{"id": rid, "year": rel.get("year"), "country": rel.get("country"), "label": s1["label"],
                 "catno": s1["catno"], "format": s1["format"], "major": [f.get("name") for f in rel.get("formats") or []],
                 "have": s1["have"], "want": s1["want"], "thumb": s1["thumb"]}]
    vinyl = [r for r in rows if any("Vinyl" in (m or "") for m in r["major"]) or "Vinyl" in (r["format"] or "")]
    pool = vinyl or rows
    sug = min(pool, key=lambda r: (r["year"] or 9999, -(r["have"] or 0)), default=None)
    for r in rows:
        r["wanted"] = mine.get(r["id"]) == "want"
        r["owned"] = mine.get(r["id"]) == "collection"
        r["this"] = r["id"] == rid
        r["suggested"] = sug is not None and r["id"] == sug["id"]
    rows.sort(key=lambda r: (not r["suggested"], not r["this"], -(r["have"] or 0)))
    return {"title": rel.get("title"), "artist": engine.summarize(rel)["artist"],
            "suggest_reason": "earliest vinyl" if vinyl else "earliest pressing", "pressings": rows}


# ---------------------------------------------------------------- digital crate (local only, never touches Discogs)
class DigitalItem(BaseModel):
    release_id: int
    track_position: str = ""     # empty = whole record
    track_title: str = ""
    track_artist: str = ""


@app.get("/api/users/{uid}/digital")
def digital_list(uid: int):
    # your own order (drag to reorder); new saves land on top
    rows = db.q("SELECT * FROM digital WHERE user_id=? ORDER BY COALESCE(sort, -created_at)", (uid,))
    mem, cpos = {}, {}
    for m in db.q("SELECT ci.crate_id, ci.item_id, COALESCE(ci.pos, ci.added_at) p FROM dcrate_items ci JOIN dcrates c ON c.id=ci.crate_id WHERE c.user_id=?", (uid,)):
        mem.setdefault(m["item_id"], []).append(m["crate_id"])
        cpos.setdefault(m["item_id"], {})[str(m["crate_id"])] = m["p"]
    return [{**json.loads(r["summary"] or "{}"), "id": r["release_id"], "item_id": r["id"], "crates": mem.get(r["id"], []), "crate_pos": cpos.get(r["id"], {}),
             "track_position": r["track_position"], "track_title": r["track_title"],
             "track_artist": r["track_artist"], "status": r["status"], "saved_at": r["created_at"], "whole": bool(r["whole"]),
             "slsk": {"user": r["slsk_user"], "name": r["slsk_name"], "state": r["slsk_state"],
                      "pct": float(r["slsk_pct"] or 0)} if r["slsk_user"] else None} for r in rows]


def break_out(uid, release_id, status="want", crates=()):
    """A whole record becomes one row per track (marked 'whole' so the record still shows as saved).
    Returns how many tracks were added; 0 if the tracklist isn't known."""
    summ = card(release_id)
    tracks = [t for t in summ.get("tracklist") or [] if t.get("position") and t.get("title")]
    if not tracks:
        return 0
    lean = {k: v for k, v in summ.items() if k != "tracklist"}
    now = time.time()
    for n, t in enumerate(tracks):
        db.x("INSERT OR IGNORE INTO digital(user_id, release_id, track_position, track_title, track_artist, status, "
             "created_at, summary, whole) VALUES (?,?,?,?,?,?,?,?,1)",
             (uid, release_id, t["position"], t["title"], t.get("artist") or summ.get("artist") or "", status,
              now - n * 0.001, json.dumps(lean)))
        if crates:
            iid = db.q1("SELECT id FROM digital WHERE user_id=? AND release_id=? AND track_position=?", (uid, release_id, t["position"]))["id"]
            db.xmany("INSERT OR IGNORE INTO dcrate_items(crate_id, item_id, added_at) VALUES (?,?,?)", [(c, iid, now) for c in crates])
    return len(tracks)


@app.post("/api/users/{uid}/digital/{item_id}/split")
def digital_split(uid: int, item_id: int):
    """Break an older whole-record row out into its tracks (keeps status and crates)."""
    r = db.q1("SELECT * FROM digital WHERE user_id=? AND id=?", (uid, item_id))
    if not r:
        raise HTTPException(404, "Not in your Digital Crates")
    if r["track_position"]:
        return {"ok": True, "tracks": 0, "keys": digital_keys(uid)}
    crates = [x["crate_id"] for x in db.q("SELECT crate_id FROM dcrate_items WHERE item_id=?", (item_id,))]
    n = break_out(uid, r["release_id"], r["status"], crates)
    if not n:
        raise HTTPException(400, "Discogs doesn't list the tracks for this record.")
    db.x("DELETE FROM dcrate_items WHERE item_id=?", (item_id,))
    db.x("DELETE FROM digital WHERE id=?", (item_id,))
    return {"ok": True, "tracks": n, "keys": digital_keys(uid)}


@app.post("/api/users/{uid}/digital/split-all")
def digital_split_all(uid: int):
    done = 0
    for r in db.q("SELECT id FROM digital WHERE user_id=? AND (track_position IS NULL OR track_position='')", (uid,)):
        try:
            digital_split(uid, r["id"]); done += 1
        except HTTPException:
            pass
    return {"ok": True, "records": done, "keys": digital_keys(uid)}


@app.post("/api/users/{uid}/digital")
def digital_add(uid: int, body: DigitalItem):
    if not body.track_position and break_out(uid, body.release_id):
        return {"ok": True, "keys": digital_keys(uid)}
    summ = card(body.release_id)
    summ.pop("tracklist", None)
    db.x("INSERT OR IGNORE INTO digital(user_id, release_id, track_position, track_title, track_artist, status, "
         "created_at, summary) VALUES (?,?,?,?,?,?,?,?)",
         (uid, body.release_id, body.track_position, body.track_title, body.track_artist, "want", time.time(),
          json.dumps(summ)))
    return {"ok": True, "keys": digital_keys(uid)}


# ---- crates inside the Digital Crates (like playlists): an item can sit in several
class CrateName(BaseModel):
    name: str


def _crate(uid, cid):
    c = db.q1("SELECT * FROM dcrates WHERE id=? AND user_id=?", (cid, uid))
    if not c:
        raise HTTPException(404, "No such crate")
    return c


@app.get("/api/users/{uid}/dcrates")
def dcrates_list(uid: int):
    return [dict(r) for r in db.q("SELECT c.id, c.name, COUNT(ci.item_id) n FROM dcrates c LEFT JOIN dcrate_items ci ON ci.crate_id=c.id "
                                  "WHERE c.user_id=? GROUP BY c.id ORDER BY c.name COLLATE NOCASE", (uid,))]


@app.post("/api/users/{uid}/dcrates")
def dcrates_add(uid: int, body: CrateName):
    name = body.name.strip()[:60] or "New crate"
    return {"id": db.x("INSERT INTO dcrates(user_id, name, created_at) VALUES (?,?,?)", (uid, name, time.time())), "name": name}


@app.patch("/api/users/{uid}/dcrates/{cid}")
def dcrates_rename(uid: int, cid: int, body: CrateName):
    _crate(uid, cid)
    db.x("UPDATE dcrates SET name=? WHERE id=?", (body.name.strip()[:60] or "Crate", cid))
    return {"ok": True}


@app.delete("/api/users/{uid}/dcrates/{cid}")
def dcrates_delete(uid: int, cid: int):
    """Deletes the crate only; the tracks stay in your Digital Crates."""
    _crate(uid, cid)
    db.x("DELETE FROM dcrate_items WHERE crate_id=?", (cid,))
    db.x("DELETE FROM dcrates WHERE id=?", (cid,))
    return {"ok": True}


class DigitalOrder(BaseModel):
    item_ids: list[int]
    crate_id: int | None = None


@app.post("/api/users/{uid}/digital/order")
def digital_order(uid: int, body: DigitalOrder):
    """Save a new order: for one crate (its playlist order) or for the whole Digital Crates list."""
    if body.crate_id:
        _crate(uid, body.crate_id)
        db.xmany("UPDATE dcrate_items SET pos=? WHERE crate_id=? AND item_id=?", [(i, body.crate_id, iid) for i, iid in enumerate(body.item_ids)])
    else:
        db.xmany("UPDATE digital SET sort=? WHERE user_id=? AND id=?", [(-1e9 + i, uid, iid) for i, iid in enumerate(body.item_ids)])
    return {"ok": True}


class CrateItems(BaseModel):
    item_ids: list[int]
    on: bool = True


@app.post("/api/users/{uid}/dcrates/{cid}/items")
def dcrates_items(uid: int, cid: int, body: CrateItems):
    _crate(uid, cid)
    mine = {r["id"] for r in db.q("SELECT id FROM digital WHERE user_id=?", (uid,))}
    ids = [i for i in body.item_ids if i in mine]
    if body.on:
        db.xmany("INSERT OR IGNORE INTO dcrate_items(crate_id, item_id, added_at) VALUES (?,?,?)", [(cid, i, time.time()) for i in ids])
    else:
        db.xmany("DELETE FROM dcrate_items WHERE crate_id=? AND item_id=?", [(cid, i) for i in ids])
    return {"ok": True}


@app.delete("/api/users/{uid}/digital/{item_id}")
def digital_remove(uid: int, item_id: int, record: int = 0):
    """record=1 (the record's USB button): remove every track that came in with the whole record."""
    r = db.q1("SELECT * FROM digital WHERE user_id=? AND id=?", (uid, item_id))
    ids = [item_id]
    if r and record and r["whole"]:
        ids = [x["id"] for x in db.q("SELECT id FROM digital WHERE user_id=? AND release_id=? AND whole=1", (uid, r["release_id"]))]
    for i in ids:
        db.x("DELETE FROM dcrate_items WHERE item_id=?", (i,))
        db.x("DELETE FROM digital WHERE user_id=? AND id=?", (uid, i))
    return {"ok": True, "keys": digital_keys(uid)}


class DigitalStatus(BaseModel):
    status: str   # want | bought


@app.post("/api/users/{uid}/digital/{item_id}/status")
def digital_status(uid: int, item_id: int, body: DigitalStatus):
    db.x("UPDATE digital SET status=? WHERE user_id=? AND id=?", (body.status, uid, item_id))
    return {"ok": True}


# ---------------------------------------------------------------- Soulseek (slskd)
class SlskCfg(BaseModel):
    url: str | None = None
    api_key: str | None = None
    formats: list[str] | None = None
    min_bitrate: int | None = None
    auto_got: bool | None = None
    free_only: bool | None = None


@app.get("/api/users/{uid}/slskd")
def slsk_get(uid: int):
    from . import slsk
    return slsk.public_cfg(slsk.get_cfg(uid))


@app.put("/api/users/{uid}/slskd")
def slsk_put(uid: int, body: SlskCfg):
    from . import slsk
    vals = body.model_dump(exclude_none=True)
    if vals.get("api_key") == "":
        vals.pop("api_key")          # blank field = keep the saved key
    return slsk.public_cfg(slsk.set_cfg(uid, **vals))


@app.post("/api/users/{uid}/slskd/test")
def slsk_test(uid: int):
    from . import slsk
    try:
        return slsk.test(slsk.get_cfg(uid))
    except slsk.SlskError as e:
        raise HTTPException(400, str(e))


def _digital_item(uid, item_id):
    r = db.q1("SELECT * FROM digital WHERE user_id=? AND id=?", (uid, item_id))
    if not r:
        raise HTTPException(404, "Not in your digital crate")
    summ = json.loads(r["summary"] or "{}")
    artist = r["track_artist"] or summ.get("artist") or ""
    title = r["track_title"] or summ.get("title") or ""
    if re.match(r"^(unknown artist|various)$", artist.strip(), re.I):
        artist = summ.get("label") or ""
    return r, artist, title


@app.get("/api/users/{uid}/digital/{item_id}/audio")
def digital_audio(uid: int, item_id: int):
    """The track's full audio as a file (the same copy the player uses to scrub and pitch), named Artist - Title."""
    from fastapi.responses import FileResponse
    from . import youtube
    r, artist, title = _digital_item(uid, item_id)
    vid = dur = None
    rel = rel_for(r["release_id"])
    if rel and r["track_title"]:
        s = engine.summarize(rel)
        tl = s.get("tracklist") or []
        t = next((t for t in tl if t.get("position") == r["track_position"]), None) or \
            next((t for t in tl if engine._norm(t.get("title")) == engine._norm(r["track_title"])), None)
        dur = (t or {}).get("duration")
        m = re.search(r"(?:v=|youtu\.be/)([\w-]{11})", (t or {}).get("video") or "")
        vid = m.group(1) if m else None
    if not vid:
        hit = youtube.best_match(artist, title, dur)      # same pick as the player
        vid = (hit or {}).get("id")
    if not vid:
        raise HTTPException(404, "Couldn't find this track on YouTube.")
    try:
        path = youtube.ensure_audio(vid)
    except Exception as e:
        raise HTTPException(502, f"Couldn't get the audio: {str(e)[:120]}")
    ext = os.path.splitext(path)[1] or ".m4a"
    name = re.sub(r'[\\/:*?"<>|]+', "", f"{artist} - {title}").strip()[:120] or vid
    return FileResponse(path, media_type="audio/mp4" if ext == ".m4a" else "application/octet-stream", filename=f"{name} (LBR){ext}")


class SlskSearch(BaseModel):
    query: str | None = None
    formats: list[str] | None = None
    min_bitrate: int | None = None
    free_only: bool | None = None


@app.post("/api/users/{uid}/digital/{item_id}/slsk/search")
def slsk_search(uid: int, item_id: int, body: SlskSearch):
    from . import slsk
    r, artist, title = _digital_item(uid, item_id)
    cfg = slsk.get_cfg(uid)
    for k in ("formats", "min_bitrate", "free_only"):
        if getattr(body, k) is not None:
            cfg[k] = getattr(body, k)
    query = (body.query or f"{artist} {title}").strip()
    return run_job(lambda p: {"query": query, "results": slsk.search(cfg, query, artist, title, progress=lambda m: p(0.5, m))})


class SlskGet(BaseModel):
    username: str
    files: list[dict]        # [{filename, size, name?}]


@app.post("/api/users/{uid}/digital/{item_id}/slsk/download")
def slsk_download(uid: int, item_id: int, body: SlskGet):
    from . import slsk
    _digital_item(uid, item_id)
    try:
        slsk.enqueue(slsk.get_cfg(uid), body.username, body.files)
    except slsk.SlskError as e:
        raise HTTPException(400, str(e))
    first = body.files[0]
    label = first.get("name") or re.split(r"[\\/]", first["filename"])[-1]
    if len(body.files) > 1:
        label = f"{len(body.files)} files · {label}…"
    db.x("UPDATE digital SET slsk_user=?, slsk_file=?, slsk_name=?, slsk_size=?, slsk_state='queued', slsk_pct='0', slsk_at=? "
         "WHERE user_id=? AND id=?", (body.username, first["filename"], label, str(first.get("size") or ""), str(time.time()), uid, item_id))
    return {"ok": True}


@app.post("/api/users/{uid}/digital/slsk/refresh")
def slsk_refresh(uid: int):
    """Update download progress for everything sent to Soulseek; optionally mark finished ones 'Got it'."""
    from . import slsk
    cfg = slsk.get_cfg(uid)
    if not cfg.get("url"):
        return {"updated": 0}
    rows = db.q("SELECT * FROM digital WHERE user_id=? AND slsk_user IS NOT NULL AND slsk_state NOT IN ('done')", (uid,))
    n = 0
    for r in rows:
        try:
            state, pct = slsk.status(cfg, r["slsk_user"], r["slsk_file"])
        except slsk.SlskError as e:
            if e.status is None or e.status in (401, 403):
                break                        # slskd itself is unreachable or refusing us
            continue
        if state == "gone" and time.time() - float(r["slsk_at"] or 0) < 60:
            continue                         # just sent: slskd may not list it yet
        if state:
            db.x("UPDATE digital SET slsk_state=?, slsk_pct=? WHERE id=?", (state, str(pct or 0), r["id"]))
            if state == "done" and cfg.get("auto_got"):
                db.x("UPDATE digital SET status='bought' WHERE id=?", (r["id"],))
            n += 1
    return {"updated": n}


class SlskAuto(BaseModel):
    item_ids: list[int] | None = None


@app.post("/api/users/{uid}/digital/slsk/auto")
def slsk_auto(uid: int, body: SlskAuto):
    """Send the whole To-get list: best confident match per item, skipping anything unclear."""
    from . import slsk
    cfg = slsk.get_cfg(uid)
    if not cfg.get("url"):
        raise HTTPException(400, "Set up Soulseek first (Digital crate → ⇣ Set up Soulseek).")
    rows = db.q("SELECT id FROM digital WHERE user_id=? AND status='want' AND (slsk_user IS NULL OR slsk_state='failed')", (uid,))
    ids = [r["id"] for r in rows if not body.item_ids or r["id"] in body.item_ids]

    def work(progress):
        sent, skipped = [], []
        for n, iid in enumerate(ids):
            r, artist, title = _digital_item(uid, iid)
            label = f"{artist} – {title}"
            progress(n / max(len(ids), 1), f"{n + 1}/{len(ids)} · {label}")
            try:
                res = slsk.search(cfg, f"{artist} {title}", artist, title, timeout_s=15)
            except slsk.SlskError as e:
                skipped.append({"label": label, "why": str(e)}); continue
            best = next((x for x in res if x["match"] >= 0.75 and      # a retry goes to someone else
                         (x["username"], x["filename"]) != (r["slsk_user"], r["slsk_file"])), None)
            if not best:
                skipped.append({"label": label, "why": "no confident match"}); continue
            try:
                slsk_download(uid, iid, SlskGet(username=best["username"], files=[best]))
            except HTTPException as e:       # one refusal shouldn't stop the rest
                skipped.append({"label": label, "why": e.detail}); continue
            sent.append({"label": label, "file": best["name"], "user": best["username"]})
        progress(1.0, f"Sent {len(sent)} of {len(ids)}")
        return {"sent": sent, "skipped": skipped}

    return run_job(work)


@app.get("/api/users/{uid}/digital/keys")
def digital_keys(uid: int):
    """'<release_id>:<track_position>' for everything saved, so the UI can show filled icons."""
    keys = {}
    for r in db.q("SELECT id, release_id, track_position, whole FROM digital WHERE user_id=?", (uid,)):
        keys[f'{r["release_id"]}:{r["track_position"]}'] = r["id"]
        if r["whole"]:
            keys.setdefault(f'{r["release_id"]}:', r["id"])     # the record itself counts as saved
    return keys


# ---------------------------------------------------------------- release + previews
@app.get("/api/release/{rid}/colors")
def cover_colors(rid: int):
    """The main colors on a record's cover, most common first: [{c: '#rrggbb', n: share}]."""
    import io
    from urllib.parse import urlparse

    from PIL import Image
    hit = db.cache_get(f"colors:{rid}")
    if hit:
        return hit
    c = card(rid)
    url = c.get("thumb") or c.get("cover") or ""
    at = urlparse(url)
    if at.scheme != "https" or not (at.hostname or "").endswith(".discogs.com"):       # only ever Discogs' own images
        raise HTTPException(404, "There's no cover to take colors from.")
    try:
        r = httpx.get(url, timeout=12, headers={"User-Agent": "RecordHole/1.0"})
        r.raise_for_status()
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception as e:
        raise HTTPException(502, "Couldn't load the cover from Discogs. Try again in a minute.") from e
    im.thumbnail((120, 120))
    q = im.quantize(8, method=Image.Quantize.MEDIANCUT)
    p, total = q.getpalette(), im.width * im.height
    out = {"colors": [{"c": "#%02x%02x%02x" % tuple(p[i * 3:i * 3 + 3]), "n": round(n / total, 3)} for n, i in sorted(q.getcolors(), reverse=True)]}
    db.cache_put(f"colors:{rid}", out)
    return out


@app.get("/api/users/{uid}/release/{rid}")
def release(uid: int, rid: int):
    u = user_or_404(uid)
    rel = Discogs(u["token"]).release(rid)
    if not rel:
        raise HTTPException(404)
    return attach_meta(engine.summarize(rel))


@app.get("/api/yt")
def yt_lookup(artist: str, title: str, duration: str = ""):
    """Full track on YouTube for a track Discogs has no video for. Embedded, never downloaded."""
    from . import youtube
    try:
        hit = youtube.best_match(artist, title, duration or None)
    except Exception as e:
        raise HTTPException(502, f"YouTube search failed: {str(e)[:120]}")
    if not hit:
        raise HTTPException(404, "No good match on YouTube")
    return hit


@app.get("/api/yt/instead")
def yt_instead(bad: str, artist: str = "", title: str = "", duration: str = ""):
    """A video wouldn't play. Is it gone for good, and is there another upload of the same track? bad: ids already tried, newest last."""
    from . import youtube
    ids = [b for b in bad.split(",") if re.fullmatch(r"[\w-]{11}", b)]
    try:
        hit = youtube.best_match(artist, title, duration or None, skip=ids) if title else None
    except Exception:
        hit = None
    return {"gone": bool(ids) and youtube.is_gone(ids[-1]), "hit": hit}


@app.get("/api/stream/{video_id}")
def stream(video_id: str, request: Request):
    """Deck mode: stream a YouTube track's audio through this server so the browser can pitch it."""
    from fastapi.responses import StreamingResponse
    from . import youtube
    if not re.fullmatch(r"[\w-]{11}", video_id):
        raise HTTPException(400, "Bad video id")
    if youtube.is_gone(video_id) and not youtube.cached_path(video_id):
        raise HTTPException(410, "That video is no longer on YouTube")
    try:
        path = youtube.ensure_audio(video_id)          # downloaded once, then served from disk
        status, headers, body = youtube.serve_file(path, request.headers.get("range"))
    except Exception as e:
        if youtube.is_gone(video_id):
            raise HTTPException(410, "That video is no longer on YouTube") from e
        try:   # fall back to relaying YouTube directly
            status, headers, body = youtube.proxy(video_id, request.headers.get("range"))
        except Exception:
            raise HTTPException(502, f"Couldn't stream that track: {str(e)[:120]}")
    return StreamingResponse(body, status_code=status, headers=headers, media_type=headers.get("Content-Type", "audio/mp4"))


@app.post("/api/prefetch/{video_id}")
def prefetch(video_id: str):
    """Start downloading a track's audio in the background (the next one in the queue)."""
    from . import youtube
    if re.fullmatch(r"[\w-]{11}", video_id):
        youtube.prefetch(video_id)
    return {"ok": True}


@app.get("/api/preview")
def preview(artist: str, title: str):
    """Fallback 30s preview from Apple when YouTube has nothing. Best match first; a clearly different track isn't offered."""
    from .analyze import _sim
    term = f"{artist} {title}".strip()
    try:
        r = httpx.get("https://itunes.apple.com/search",
                      params={"term": term, "media": "music", "entity": "song", "limit": 10}, timeout=10)
        score = lambda h: _sim(title, h.get("trackName")) * 0.6 + _sim(artist, h.get("artistName")) * 0.4
        hits = sorted((h for h in r.json().get("results", []) if h.get("previewUrl") and score(h) >= 0.72), key=score, reverse=True)
    except Exception:
        hits = []
    return [{"url": h["previewUrl"], "title": f"{h.get('artistName')} – {h.get('trackName')}"} for h in hits]


# ---------------------------------------------------------------- sets
class NewSet(BaseModel):
    name: str
    notes: str = ""


class SetItem(BaseModel):
    release_id: int
    track_position: str = ""
    track_title: str = ""


class SetItemPatch(BaseModel):
    track_position: str | None = None
    track_title: str | None = None
    bpm: str | None = None
    key: str | None = None
    tags: list[str] | None = None


class SetPatch(BaseModel):
    name: str | None = None
    notes: str | None = None
    master_bpm: str | None = None


@app.patch("/api/sets/{sid}")
def patch_set(sid: int, body: SetPatch):
    for f in ("name", "notes", "master_bpm"):
        v = getattr(body, f)
        if v is not None:
            db.x(f"UPDATE sets SET {f}=? WHERE id=?", (v.strip() or None if f == "master_bpm" else v, sid))
    return get_set(sid)


@app.get("/api/users/{uid}/tracks")
def tracks(uid: int, src: str = "collection", q: str = "", limit: int = 300):
    """Every track on your records (from cached details), searchable: the 'Tracks' library."""
    if src == "digital":
        ids = [r["release_id"] for r in db.q("SELECT DISTINCT release_id FROM digital WHERE user_id=?", (uid,))]
    else:
        ids = [r["release_id"] for r in db.q("SELECT release_id FROM items WHERE user_id=? AND kind=?",
                                             (uid, "want" if src == "want" else "collection"))]
    q = q.lower().strip()
    out = []
    for rid in ids:
        c = card(rid)
        for t in c.get("tracklist") or []:
            row = {"release_id": rid, "position": t["position"], "title": t["title"],
                   "artist": t.get("artist") or c.get("artist"), "record": c.get("title"), "record_artist": c.get("artist"),
                   "label": c.get("label"), "alt_bpm": t.get("alt_bpm"),
                   "catno": c.get("catno"), "year": c.get("year"), "duration": t.get("duration"),
                   "bpm": t.get("bpm"), "bpm_ok": t.get("bpm_ok"), "key": t.get("key"), "video": t.get("video"), "thumb": c.get("thumb"),
                   "styles": c.get("styles")}
            if q and q not in " ".join(str(v or "") for v in (row["title"], row["artist"], row["record"],
                                                              row["label"], row["catno"], row["bpm"], row["key"])).lower():
                continue
            out.append(row)
    out.sort(key=lambda r: (not (r["bpm"] or r["key"]), (r["artist"] or "").lower(), r["record"] or "", r["position"] or ""))
    return {"total": len(out), "tracks": out[:limit]}


@app.get("/api/users/{uid}/attention")
def needs_attention(uid: int):
    """Tracks in the collection with no BPM or key, or a scanned BPM that looks wrong."""
    from . import attention
    user_or_404(uid)
    ts, notes = tracks(uid, "collection", "", 10 ** 9)["tracks"], {}
    for t in ts:
        rid = t["release_id"]
        if rid not in notes:
            notes[rid] = notes_bpms(rid)
        t["discogs_bpm"] = notes[rid].get(t["position"])
    return attention.find(ts)


@app.get("/api/users/{uid}/sets")
def list_sets(uid: int):
    return db.q("SELECT s.*, (SELECT COUNT(*) FROM set_items i WHERE i.set_id=s.id) n FROM sets s "
                "WHERE user_id=? ORDER BY created_at DESC", (uid,))


@app.post("/api/users/{uid}/sets")
def create_set(uid: int, body: NewSet):
    sid = db.x("INSERT INTO sets(user_id, name, notes, created_at) VALUES (?,?,?,?)",
               (uid, body.name, body.notes, time.time()))
    return db.q1("SELECT * FROM sets WHERE id=?", (sid,))


@app.get("/api/sets/{sid}")
def get_set(sid: int):
    s = db.q1("SELECT * FROM sets WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    items = db.q("SELECT * FROM set_items WHERE set_id=? ORDER BY sort", (sid,))
    owned = owned_ids(s["user_id"])
    coll = {r["release_id"] for r in db.q("SELECT release_id FROM items WHERE user_id=? AND kind='collection'",
                                          (s["user_id"],))}
    s["items"] = [{**card(i["release_id"]), "track_position": i["track_position"], "track_title": i["track_title"],
                   "sort": i["sort"], "bpm": i["bpm"], "key": i["mkey"], "duration": i["duration"],
                   "tags": [t.strip() for t in (i["tags"] or "").split(",") if t.strip()],
                   "meta": meta_public(db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?",
                                             (i["release_id"], i["track_position"]))) if i["track_position"] else None,
                   "in_collection": i["release_id"] in coll, "wanted": i["release_id"] in owned - coll}
                  for i in items]
    return s


@app.delete("/api/sets/{sid}")
def delete_set(sid: int):
    db.x("DELETE FROM set_items WHERE set_id=?", (sid,))
    db.x("DELETE FROM sets WHERE id=?", (sid,))
    return {"ok": True}


@app.post("/api/sets/{sid}/items")
def add_set_item(sid: int, body: SetItem):
    had = db.q1("SELECT track_position FROM set_items WHERE set_id=? AND release_id=?", (sid, body.release_id))
    if had and not body.track_position:
        return get_set(sid)                  # already in the set: keep the track you chose
    n = db.q1("SELECT COALESCE(MAX(sort), 0) + 1 n FROM set_items WHERE set_id=?", (sid,))["n"]
    db.x("INSERT INTO set_items(set_id, release_id, track_position, track_title, sort, summary, duration) "
         "VALUES (?,?,?,?,?,?,?) ON CONFLICT(set_id, release_id) DO UPDATE SET "
         "track_position=excluded.track_position, track_title=excluded.track_title, duration=excluded.duration",
         (sid, body.release_id, body.track_position, body.track_title, n, None,
          _duration(body.release_id, body.track_position)))
    m = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (body.release_id, body.track_position))
    if m or (had and had["track_position"] != body.track_position):      # a different track: don't keep the old one's BPM
        db.x("UPDATE set_items SET bpm=?, mkey=? WHERE set_id=? AND release_id=?",
             (m["bpm"] if m else None, m["mkey"] if m else None, sid, body.release_id))
    return get_set(sid)


def _duration(rid, pos):
    rel = db.cache_get(f"release:{rid}") or {}
    for t in rel.get("tracklist") or []:
        if t.get("position") == pos:
            return t.get("duration") or None
    return None


@app.patch("/api/sets/{sid}/items/{rid}")
def patch_set_item(sid: int, rid: int, body: SetItemPatch):
    if body.track_position is not None:
        db.x("UPDATE set_items SET track_position=?, track_title=?, duration=? WHERE set_id=? AND release_id=?",
             (body.track_position, body.track_title or "", _duration(rid, body.track_position), sid, rid))
    if body.track_position:
        m = db.q1("SELECT * FROM track_meta WHERE release_id=? AND position=?", (rid, body.track_position))
        db.x("UPDATE set_items SET bpm=?, mkey=? WHERE set_id=? AND release_id=?",
             (m["bpm"] if m else None, m["mkey"] if m else None, sid, rid))
    if body.bpm is not None:
        db.x("UPDATE set_items SET bpm=? WHERE set_id=? AND release_id=?", (body.bpm, sid, rid))
    if body.key is not None:
        db.x("UPDATE set_items SET mkey=? WHERE set_id=? AND release_id=?", (body.key, sid, rid))
    if body.tags is not None:
        db.x("UPDATE set_items SET tags=? WHERE set_id=? AND release_id=?",
             (",".join(t.strip() for t in body.tags if t.strip()), sid, rid))
    if body.bpm is not None or body.key is not None:
        it = db.q1("SELECT track_position FROM set_items WHERE set_id=? AND release_id=?", (sid, rid))
        if it:
            save_meta(rid, it["track_position"], body.bpm, body.key, db.q1("SELECT user_id FROM sets WHERE id=?", (sid,))["user_id"])
    return get_set(sid)


@app.get("/api/sets/{sid}/next")
def set_next(sid: int):
    s = db.q1("SELECT * FROM sets WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    in_set = [r for r in (rel_for(i["release_id"]) for i in
                          db.q("SELECT release_id FROM set_items WHERE set_id=? ORDER BY sort", (sid,))) if r]
    coll = [r for r in (rel_for(i["release_id"]) for i in db.q(
        "SELECT release_id FROM items WHERE user_id=? AND kind='collection'", (s["user_id"],))) if r]
    return engine.next_from(in_set, coll)


@app.delete("/api/sets/{sid}/items/{rid}")
def remove_set_item(sid: int, rid: int):
    db.x("DELETE FROM set_items WHERE set_id=? AND release_id=?", (sid, rid))
    return get_set(sid)


class Order(BaseModel):
    release_ids: list[int]


@app.post("/api/sets/{sid}/order")
def reorder(sid: int, body: Order):
    for i, rid in enumerate(body.release_ids):
        db.x("UPDATE set_items SET sort=? WHERE set_id=? AND release_id=?", (i + 1, sid, rid))
    return get_set(sid)


@app.get("/api/sets/{sid}/export.csv", response_class=PlainTextResponse)
def export_set(sid: int):
    s = get_set(sid)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["#", "Artist", "Record", "Track", "Track title", "BPM", "Key", "Time", "Label", "Cat#", "Year",
                "Have it", "Discogs"])
    for i, it in enumerate(s["items"], 1):
        w.writerow([i, it.get("artist"), it.get("title"), it.get("track_position"), it.get("track_title"),
                    it.get("bpm"), it.get("key"), it.get("duration"), it.get("label"), it.get("catno"),
                    it.get("year"), "yes" if it.get("in_collection") else "to buy", it.get("uri")])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=\"set.csv\"; filename*=UTF-8''{quote(s['name'], safe='')}.csv"})


# ---------------------------------------------------------------- the Decks tab, and printers on a Mac
from . import decks, printers  # noqa: E402  (it uses the functions above)
app.include_router(decks.router)
app.include_router(printers.router)


# ---------------------------------------------------------------- frontend
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(os.path.join(STATIC, "favicon.ico"), media_type="image/x-icon")


@app.get("/")
def index():
    """index.html with versioned links to the CSS/JS, so every browser (LAN, Tailscale, iPad home screen)
    picks up a new build right away instead of running a cached copy."""
    from fastapi.responses import HTMLResponse
    html = open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
    for f in ("style.css", "app.js", "decks.js", "shelf.js", "colors.js"):
        v = int(os.path.getmtime(os.path.join(STATIC, f)))
        html = html.replace(f'"/static/{f}"', f'"/static/{f}?v={v}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def revalidate_static(request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path == "/":
        resp.headers["Cache-Control"] = "no-cache"
    return resp
