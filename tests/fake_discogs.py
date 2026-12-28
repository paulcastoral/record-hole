"""A tiny fake Discogs: a few labels, artists and credited people wired together,
enough to exercise sync + dig without network access."""
import json
import random
import re

import httpx
import os
import urllib.parse


def _demo_images(rid):
    """Screenshot demos only (FAKE_IMAGES=1): front, back and label photos as inline SVGs."""
    if not os.environ.get("FAKE_IMAGES"):
        return []
    out = []
    for n, (kind, bg, fg) in enumerate((("primary", "#2d4b8f", "#f2c84b"), ("secondary", "#e8d9b0", "#2b2a28"), ("secondary", "#d64b2a", "#fff"))):
        label = ["FRONT", "BACK", "LABEL"][n]
        svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='600' height='600'><rect width='600' height='600' fill='{bg}'/>"
               f"<circle cx='300' cy='300' r='{230 if n != 1 else 0}' fill='#111'/><circle cx='300' cy='300' r='80' fill='{fg}'/>"
               f"<text x='300' y='{560 if n != 1 else 300}' font-size='44' font-family='sans-serif' text-anchor='middle' fill='{fg if n != 0 else '#fff'}'>{label} {rid}</text></svg>")
        uri = "data:image/svg+xml," + urllib.parse.quote(svg)
        out.append({"type": kind, "uri": uri, "uri150": uri, "width": 600, "height": 600})
    return out

rng = random.Random(7)
LABELS = {1: "Strictly Rhythm", 2: "Nervous Records", 3: "Prescription", 4: "Trax Records", 5: "Wax Trax!"}
STYLES = {1: ["Deep House", "Garage House"], 2: ["House", "Garage House"], 3: ["Deep House", "Chicago House"],
          4: ["Acid House", "Chicago House"], 5: ["Industrial", "EBM"]}
ARTISTS = {100 + i: n for i, n in enumerate(
    ["Kerri Chandler", "Ron Trent", "Chez Damier", "Larry Heard", "DJ Pierre", "Romanthony", "Blaze",
     "Masters At Work", "Joe Claussell", "Ministry", "Front 242", "Armando", "Marshall Jefferson", "Mood II Swing"])}
PEOPLE = {300 + i: n for i, n in enumerate(["Louie Vega", "Kenny Dope", "Tony Humphries", "Herb Powers Jr", "François K"])}

RELEASES = {}
rid = 1000
for label_id in LABELS:
    for k in range(25):
        rid += 1
        if label_id == 5:
            artist_ids = [rng.choice([109, 110])]
        else:
            artist_ids = [rng.choice([a for a in ARTISTS if a not in (109, 110)])]
        credits = [{"id": p, "name": PEOPLE[p], "role": rng.choice(["Remix", "Mastered By", "Producer", "Keyboards"])}
                   for p in rng.sample(list(PEOPLE), rng.randint(0, 2))] if label_id != 5 else []
        RELEASES[rid] = {
            "id": rid, "title": f"Track Pack {rid}", "year": 1988 + (rid % 20),
            "artists": [{"id": a, "name": ARTISTS[a]} for a in artist_ids],
            "labels": [{"id": label_id, "name": LABELS[label_id], "catno": f"CAT-{rid}"}],
            "extraartists": credits,
            "styles": STYLES[label_id], "genres": ["Electronic"],
            "formats": [{"name": "Vinyl", "descriptions": ['12"', "33 ⅓ RPM"]}],
            "community": {"have": rng.randint(5, 4000), "want": rng.randint(5, 3000),
                          "rating": {"average": round(rng.uniform(3, 5), 2), "count": rng.randint(1, 80)}},
            "num_for_sale": rng.randint(0, 40),
            "videos": [{"uri": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "title": f"{ARTISTS[artist_ids[0]]} - Original Mix"},
                       {"uri": "https://www.youtube.com/watch?v=bbbbbbbbbbb", "title": f"{ARTISTS[artist_ids[0]]} - Dub (1990)"}] if rid % 3 else [],
            "master_id": rid, "country": "US",
            "tracklist": [{"position": "A1", "title": "Original Mix", "duration": "6:40", "type_": "track"},
                          {"position": "B1", "title": "Dub", "duration": "7:10", "type_": "track"}],
            "images": _demo_images(rid), "uri": f"https://www.discogs.com/release/{rid}", "lowest_price": 12.5,
        }

OTHER = [i for i in RELEASES if RELEASES[i]["labels"][0]["id"] in (4, 2)][::2]
COLLECTION = [i for i in RELEASES if RELEASES[i]["labels"][0]["id"] in (1, 3)][::3]
_own = [RELEASES[i]["artists"][0]["id"] for i in COLLECTION]
_not_own = [a for a in ARTISTS if a not in _own and a not in (109, 110)]
ALIAS = (_own[0], _not_own[0])   # (owned artist, their alias you don't own), picked from the data
WANTS = [i for i in RELEASES if RELEASES[i]["labels"][0]["id"] == 2][:2]
calls = {"n": 0}


def pressing(pid):
    """Synthetic other pressings: +100000 = later vinyl reissue (UK), +200000 = CD."""
    base = RELEASES.get(pid - 100000) or RELEASES.get(pid - 200000)
    if not base:
        return None
    cd = pid - 200000 in RELEASES
    return {**base, "id": pid, "year": base["year"] + (20 if cd else 10), "country": "Germany" if cd else "UK",
            "formats": [{"name": "CD" if cd else "Vinyl", "descriptions": []}],
            "labels": [{**base["labels"][0], "catno": base["labels"][0]["catno"] + ("CD" if cd else "R")}],
            "community": {"have": 50, "want": 9}}


def basic(r):
    return {k: r[k] for k in ("id", "title", "year", "artists", "labels", "styles", "genres", "formats")} | {"thumb": ""}


def page(items, req, key):
    per = int(req.url.params.get("per_page", 50)); p = int(req.url.params.get("page", 1))
    chunk = items[(p - 1) * per: p * per]
    return {"pagination": {"page": p, "pages": max(1, -(-len(items) // per))}, key: chunk}


ADDED = []


def handler(req: httpx.Request):
    calls["n"] += 1
    path = req.url.path
    j = lambda d, s=200: httpx.Response(s, json=d, headers={"X-Discogs-Ratelimit-Remaining": "50"})
    if path == "/oauth/identity":
        return j({"username": "testdigger"})
    if path.endswith("/collection/folders"):
        return j({"folders": [{"id": 0, "name": "All", "count": len(COLLECTION)}, {"id": 5, "name": "House", "count": 3}]})
    if path.endswith("/collection/value"):
        return j({"minimum": "$1,204.10", "median": "$2,311.55", "maximum": "$4,870.00"})
    if path.endswith("/collection/folders/0/releases"):
        ids = OTHER if "/users/otherdigger/" in path else [] if "/users/privateguy/" in path else COLLECTION
        return j(page([{"id": i, "folder_id": 5 if n < 3 else 1, "date_added": "2026-01-01",
                        "basic_information": basic(RELEASES[i])} for n, i in enumerate(ids)], req, "releases"))
    m = re.match(r"/users/\w+/wants/(\d+)$", path)
    if m:
        return j({"id": int(m.group(1))}, 201) if req.method == "PUT" else httpx.Response(204)
    m = re.match(r"/users/\w+/collection/folders/1/releases/(\d+)(?:/instances/(\d+))?$", path)
    if m:
        ADDED.append((req.method, int(m.group(1)), m.group(2)))
        return httpx.Response(204) if req.method == "DELETE" else j({"instance_id": 777}, 201)
    if path.endswith("/wants"):
        return j(page([{"id": i, "date_added": "2026-01-02", "basic_information": basic(RELEASES[i])} for i in WANTS], req, "wants"))
    m = re.match(r"/releases/(\d+)$", path)
    if m:
        rid_ = int(m.group(1))
        r = RELEASES.get(rid_) or pressing(rid_)
        return j(r) if r else j({"message": "nope"}, 404)
    m = re.match(r"/masters/(\d+)/versions$", path)
    if m:
        base = RELEASES.get(int(m.group(1)))
        if not base:
            return j({"message": "nope"}, 404)
        vs = []
        for r in (pressing(base["id"] + 200000), base, pressing(base["id"] + 100000)):
            vs.append({"id": r["id"], "title": r["title"], "label": r["labels"][0]["name"], "catno": r["labels"][0]["catno"],
                       "country": r["country"], "released": str(r["year"]), "format": r["formats"][0]["name"] + ", 12\"",
                       "major_formats": [r["formats"][0]["name"]], "thumb": "",
                       "stats": {"community": {"in_collection": r["community"]["have"], "in_wantlist": r["community"]["want"]}}})
        return j({"pagination": {"page": 1, "pages": 1}, "versions": vs})
    m = re.match(r"/labels/(\d+)/releases$", path)
    if m:
        lid = int(m.group(1))
        items = [{"id": r["id"], "title": r["title"], "artist": r["artists"][0]["name"], "year": r["year"],
                  "catno": r["labels"][0]["catno"], "thumb": "",
                  "stats": {"community": {"in_collection": r["community"]["have"], "in_wantlist": r["community"]["want"]}}} for r in RELEASES.values() if r["labels"][0]["id"] == lid]
        return j(page(items, req, "releases"))
    m = re.match(r"/artists/(\d+)/releases$", path)
    if m:
        aid = int(m.group(1))
        items = []
        for r in RELEASES.values():
            if any(a["id"] == aid for a in r["artists"]):
                items.append({"id": r["id"], "type": "release", "role": "Main", "title": r["title"],
                              "artist": r["artists"][0]["name"], "year": r["year"], "thumb": ""})
            elif any(a["id"] == aid for a in r["extraartists"]):
                items.append({"id": r["id"], "type": "release", "role": "Remix", "title": r["title"],
                              "artist": r["artists"][0]["name"], "year": r["year"], "thumb": ""})
        return j(page(items, req, "releases"))
    if path == "/database/search":
        q = (req.url.params.get("q") or req.url.params.get("track") or "").lower(); t = req.url.params.get("type")
        if t == "artist":
            res = [{"id": a, "type": "artist", "title": n, "thumb": ""} for a, n in ARTISTS.items() if q in n.lower()]
        elif t == "label":
            res = [{"id": l, "type": "label", "title": n, "thumb": ""} for l, n in LABELS.items() if q in n.lower()]
        else:
            res = [{"id": r["id"], "type": "release", "title": f"{r['artists'][0]['name']} - {r['title']}", "year": str(r["year"]),
                    "label": [r["labels"][0]["name"]], "catno": r["labels"][0]["catno"], "format": ["Vinyl", '12"'],
                    "style": r["styles"], "country": "US", "thumb": "", "cover_image": "", "master_id": r["master_id"],
                    "community": r["community"]}
                   for r in RELEASES.values() if q in (r["title"] + r["artists"][0]["name"] + r["labels"][0]["name"]).lower()]
        return j(page(res, req, "results"))
    m = re.match(r"/(artist|label)s/(\d+)$", path)
    if m:
        eid = int(m.group(2))
        name = (ARTISTS if m.group(1) == "artist" else LABELS).get(eid)
        extra = {"aliases": [{"id": ALIAS[1], "name": ARTISTS[ALIAS[1]]}]} if (m.group(1) == "artist" and eid == ALIAS[0]) else {}
        return j({"id": eid, "name": name, "profile": f"Fake profile for {name}", "images": [], **extra}) if name else j({}, 404)
    return j({"message": f"unhandled {path}"}, 404)


transport = httpx.MockTransport(handler)
