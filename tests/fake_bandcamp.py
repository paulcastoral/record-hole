"""A tiny fake Bandcamp for tests and offline demos: the search endpoint plus two release pages
built the way Bandcamp builds them (data-tralbum attribute + ld+json), with fake mp3 links."""
import html
import json

import httpx

TRALBUM = {
    "artist": "Night Dub Unit",
    "art_id": 1234567,
    "current": {"title": "Low Tide EP", "release_date": "14 Mar 2025 00:00:00 GMT"},
    "trackinfo": [
        {"track_num": 1, "title": "Low Tide", "duration": 412.5, "artist": None,
         "file": {"mp3-128": "https://t4.bcbits.com/stream/aaa/mp3-128/111?p=0&ts=1&t=tok1"}},
        {"track_num": 2, "title": "Harbour Lights (Dub)", "duration": 389.0, "artist": "Night Dub Unit",
         "file": {"mp3-128": "https://t4.bcbits.com/stream/bbb/mp3-128/222?p=0&ts=1&t=tok2"}},
        {"track_num": 3, "title": "Bonus Beat", "duration": 120.0, "artist": "Guest Feature", "file": None},
    ],
}
LD = {
    "@type": "MusicAlbum", "name": "Low Tide EP",
    "byArtist": {"@type": "MusicGroup", "name": "Night Dub Unit"},
    "publisher": {"@type": "MusicGroup", "name": "Harbour Records"},
    "datePublished": "14 Mar 2025 00:00:00 GMT",
    "image": "https://f4.bcbits.com/img/a1234567_10.jpg",
    "keywords": ["Electronic", "dub techno", "deep house", "Portland"],
    "albumRelease": [{"@type": "MusicRelease", "name": "Low Tide EP", "catalogNumber": "HBR012"}],
}
TRACK_TRALBUM = {"artist": "Solo Act", "art_id": 99,
                 "current": {"title": "One Off", "release_date": "02 Jan 2024 00:00:00 GMT"},
                 "trackinfo": [{"track_num": None, "title": "One Off", "duration": 300,
                                "file": {"mp3-128": "//t4.bcbits.com/stream/ccc/mp3-128/333?t=tok3"}}]}


def page(tralbum, ld):
    return (f'<html><head><script type="application/ld+json">{json.dumps(ld)}</script></head><body>'
            f'<script data-tralbum="{html.escape(json.dumps(tralbum))}" src="x.js"></script></body></html>')


SEARCH = {"auto": {"results": [
    {"type": "a", "name": "Low Tide EP", "band_name": "Night Dub Unit",
     "item_url_path": "https://harbourrecords.bandcamp.com/album/low-tide-ep", "img": "https://f4.bcbits.com/img/a1234567_9.jpg",
     "tag_names": ["dub techno"]},
    {"type": "b", "name": "Harbour Records", "is_label": True, "item_url_root": "https://harbourrecords.bandcamp.com",
     "location": "Portland, Oregon", "genre_name": "electronic"},
    {"type": "b", "name": "Night Dub Unit", "is_label": False, "item_url_root": "https://nightdub.example"},
    {"type": "t", "name": "One Off", "band_name": "Solo Act", "item_url_path": "https://soloact.bandcamp.com/track/one-off", "art_id": 99},
]}}

calls = []


def handler(request: httpx.Request):
    calls.append(str(request.url))
    u = str(request.url)
    if u.startswith("https://bandcamp.com/api/bcsearch_public_api"):
        filt = json.loads(request.content).get("search_filter")
        res = [r for r in SEARCH["auto"]["results"] if not filt or r["type"] == filt]
        return httpx.Response(200, json={"auto": {"results": res}})
    if u.rstrip("/") == "https://harbourrecords.bandcamp.com/album/low-tide-ep":
        return httpx.Response(200, text=page(TRALBUM, LD))
    if u.rstrip("/") == "https://soloact.bandcamp.com/track/one-off":
        return httpx.Response(200, text=page(TRACK_TRALBUM, {"@type": "MusicRecording", "name": "One Off",
                                                             "byArtist": {"name": "Solo Act"}, "publisher": {"name": "Solo Act"}}))
    return httpx.Response(404, text="not found")


transport = httpx.MockTransport(handler)
