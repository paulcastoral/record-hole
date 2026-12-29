"""A label printer plugged into somebody's Mac.

The server can't reach a USB printer on another computer, so a small script on the Mac (app/helper/record_hole_printer.sh) asks for
labels, prints them, and reports back. The Mac only makes outgoing calls. Its address in label settings is "mac:<name>".
"""
import asyncio
import collections
import logging
import os
import re
import threading
import time
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import labels

router = APIRouter()
SCRIPT = os.path.join(os.path.dirname(__file__), "helper", "record_hole_printer.sh")
ASK = 20              # seconds the Mac waits for a label before asking again
GONE = 15             # seconds of silence before it counts as off
ANSWER = 30           # seconds to wait for the Mac to say how it went
ID = r"^[a-z0-9-]{1,60}$"


class Mac:
    def __init__(self):
        self.name, self.seen, self.waiting, self.taken = "", 0.0, collections.deque(), {}

    def on(self):
        return time.time() - self.seen < GONE or bool(self.taken)


class Job:
    def __init__(self, data):
        self.id, self.data, self.done, self.error = uuid.uuid4().hex, data, threading.Event(), ""


MACS = {}
LOCK = threading.Lock()


def submit(target, data):
    """Print on a Mac and wait to hear how it went. A label that isn't picked up is dropped, so it can't come out hours later."""
    with LOCK:
        mac = MACS.get(target.removeprefix("mac:"))
        if not mac or not mac.on():
            raise labels.LabelError("The Mac with the printer isn't answering. Is it awake? If it's new, run the setup command on it.")
        job = Job(data)
        mac.waiting.append(job)
    job.done.wait(ANSWER)
    with LOCK:
        taken = mac.taken.pop(job.id, None)
        if job in mac.waiting:
            mac.waiting.remove(job)
        if job.done.is_set():
            if job.error:
                raise labels.LabelError(job.error)
            return
    raise labels.LabelError("The Mac took the label but never said it printed. Check the printer before trying again." if taken
                            else "The Mac with the printer didn't answer. Is it awake?")


@router.get("/api/printers")
def printers():
    with LOCK:
        return [{"id": f"mac:{k}", "name": m.name, "on": m.on()} for k, m in MACS.items()]


@router.get("/api/printer/next")
async def next_label(request: Request, id: str = Query(pattern=ID), name: str = Query("", max_length=80)):
    """The Mac waits here. 200: a label in the printer's language. 204: nothing yet, ask again."""
    with LOCK:
        mac = MACS.setdefault(id, Mac())
        mac.name = name or id
    end = time.time() + ASK
    while time.time() < end:
        if await request.is_disconnected():
            break
        with LOCK:
            mac.seen = time.time()
            if mac.waiting:
                job = mac.waiting.popleft()
                mac.taken[job.id] = job
                return Response(job.data, media_type="application/octet-stream", headers={"X-Job": job.id})
        await asyncio.sleep(0.25)
    return Response(status_code=204)


class Done(BaseModel):
    id: str = Field(pattern=ID)
    job: str
    error: str = Field("", max_length=300)


@router.post("/api/printer/done")
def done(body: Done):
    with LOCK:
        mac = MACS.get(body.id)
        job = mac and mac.taken.pop(body.job, None)
        if job:
            mac.seen = time.time()
            job.error = body.error
            job.done.set()
    return {"ok": bool(job)}


@router.get("/api/printer/on")
def is_on(id: str = Query(pattern=ID)):
    with LOCK:
        if id not in MACS or not MACS[id].on():
            raise HTTPException(404, "Not connected")
    return {"ok": True}


@router.get("/api/printer/setup", include_in_schema=False)
def setup(request: Request):
    """The script, with this server's address filled in."""
    at = request.headers.get("host", "")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(:\d{1,5})?", at):          # it goes into a shell script
        raise HTTPException(400, "Open this through Record Hole's normal address.")
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    with open(SCRIPT, encoding="utf-8") as f:
        return PlainTextResponse(f.read().replace("__RECORD_HOLE__", f"http{'s' if https else ''}://{at}"), headers={"Cache-Control": "no-store"})


class NotAsking(logging.Filter):
    """The Mac asks all day long; keep that out of the server's log."""

    def filter(self, record):
        return "/api/printer/next" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(NotAsking())
