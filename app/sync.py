"""Pull a user's collection + wantlist from Discogs and cache full release details."""
import time

from . import db
from .discogs import Discogs


def _basic_summary(rid, bi):
    return {
        "id": rid,
        "title": bi.get("title"),
        "artist": ", ".join(a.get("name", "") for a in bi.get("artists", [])),
        "year": bi.get("year"),
        "label": (bi.get("labels") or [{}])[0].get("name"),
        "catno": (bi.get("labels") or [{}])[0].get("catno"),
        "thumb": bi.get("thumb") or bi.get("cover_image"),
        "styles": bi.get("styles") or [],
        "genres": bi.get("genres") or [],
    }


def sync_user(user, progress):
    d = Discogs(user["token"])
    uname = user["username"]

    progress(0.02, "Reading folders")
    folders = d.folders(uname)
    db.replace_rows("DELETE FROM folders WHERE user_id=?", (user["id"],), "INSERT INTO folders VALUES (?,?,?,?)",
                    [(user["id"], f["id"], f["name"], f.get("count", 0)) for f in folders])

    rows = []
    progress(0.05, "Reading collection")
    for it in d.collection(uname):
        bi = it.get("basic_information", {})
        rows.append((user["id"], it["id"], "collection", it.get("folder_id"), it.get("date_added")))
        db.cache_put(f"basic:{it['id']}", _basic_summary(it["id"], bi))
        db.cache_put(f"bi:{it['id']}", bi)
    progress(0.10, "Reading wantlist")
    for it in d.wants(uname):
        bi = it.get("basic_information", {})
        rows.append((user["id"], it["id"], "want", None, it.get("date_added")))
        db.cache_put(f"basic:{it['id']}", _basic_summary(it["id"], bi))
        db.cache_put(f"bi:{it['id']}", bi)

    val = d.collection_value(uname)
    if val:
        db.cache_put(f"value:{user['id']}", val)

    db.replace_rows("DELETE FROM items WHERE user_id=?", (user["id"],), "INSERT OR REPLACE INTO items VALUES (?,?,?,?,?)", rows)

    # Full details give us credits (remixers, engineers, players) and tracklists.
    ids = sorted({r[1] for r in rows})
    missing = [i for i in ids if d.release(i, fetch=False) is None]
    for n, rid in enumerate(missing):
        progress(0.12 + 0.86 * n / max(len(missing), 1),
                 f"Reading record details {n + 1}/{len(missing)} (first sync is slow: Discogs allows ~1/sec)")
        d.release(rid)

    db.x("UPDATE users SET last_sync=? WHERE id=?", (time.time(), user["id"]))
    progress(1.0, f"Synced {sum(1 for r in rows if r[2] == 'collection')} records, "
                  f"{sum(1 for r in rows if r[2] == 'want')} wants")
    return {"collection": sum(1 for r in rows if r[2] == "collection"),
            "wants": sum(1 for r in rows if r[2] == "want"),
            "api_calls": d.calls}


def load_crate(user, username, progress, detail_sample=40):
    """Read anyone's *public* Discogs collection so you can dig from it."""
    from .engine import basic_to_rel
    d = Discogs(user["token"])
    progress(0.05, f"Reading {username}'s collection")
    rels = []
    for it in d.collection(username):
        bi = it.get("basic_information", {})
        db.cache_put(f"bi:{it['id']}", bi)
        rels.append(basic_to_rel(bi, it["id"]))
        if len(rels) % 100 == 0:
            progress(0.1, f"Read {len(rels)} records")
    if not rels:
        raise ValueError(f"{username}'s collection is empty or private.")
    # Credits need full details: read a sample (cached, so repeat loads get faster).
    missing = [r["id"] for r in rels if d.release(r["id"], fetch=False) is None]
    import random
    sample = random.sample(missing, min(detail_sample, len(missing)))
    for n, rid in enumerate(sample):
        progress(0.15 + 0.8 * n / max(len(sample), 1), f"Reading credits {n + 1}/{len(sample)}")
        d.release(rid)
    db.cache_put(f"crate:{username.lower()}", {"username": username, "ids": [r["id"] for r in rels],
                                               "loaded": time.time()})
    progress(1.0, f"Loaded {len(rels)} records from {username}")
    return {"username": username, "count": len(rels)}
