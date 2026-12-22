"""Bandcamp tab routes: /api/bc/*"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from . import bandcamp
from .bandcamp import BandcampError

router = APIRouter(prefix="/api/bc")


def _ok(url):
    if not bandcamp.allowed(url):
        raise HTTPException(400, "Only Bandcamp pages can be opened here")


@router.get("/search")
def bc_search(q: str, kind: str = "album"):
    try:
        return bandcamp.search(q, kind)
    except BandcampError as e:
        raise HTTPException(502, str(e))


@router.get("/release")
def bc_release(url: str):
    _ok(url)
    try:
        return bandcamp.with_meta(bandcamp.release(url))
    except BandcampError as e:
        raise HTTPException(502, str(e))


@router.get("/stream")
def bc_stream(url: str, pos: str):
    """Sends the browser to a fresh copy of the track's mp3 (Bandcamp's links expire).
    The browser plays it in the normal audio player, so pitch and Master Tempo work."""
    _ok(url)
    try:
        return RedirectResponse(bandcamp.stream_url(url, pos), status_code=302)
    except BandcampError as e:
        raise HTTPException(404, str(e))


class TrackReq(BaseModel):
    url: str
    pos: str
    overwrite: bool = False
    bpm: str | None = None      # manual edit; "" clears
    key: str | None = None


@router.post("/analyze")
def bc_analyze(body: TrackReq):
    """Detect BPM + key from the track's Bandcamp audio (a background job, a few seconds) and save it."""
    from .main import run_job
    _ok(body.url)
    return run_job(lambda p: bandcamp.analyze_track(body.url, body.pos, body.overwrite, lambda m: p(0.5, m)))


@router.post("/meta")
def bc_meta(body: TrackReq):
    _ok(body.url)
    try:
        return bandcamp.set_manual(body.url, body.pos, body.bpm, body.key)
    except BandcampError as e:
        raise HTTPException(404, str(e))


@router.get("/similar")
def bc_similar(bpm: float, tol: float = 0.04, url: str = "", pos: str = "", limit: int = 30):
    return bandcamp.similar(bpm, min(max(tol, 0.005), 0.16), (url, pos) if url else None, min(limit, 100))


@router.get("/stats")
def bc_stats():
    return bandcamp.stats()
