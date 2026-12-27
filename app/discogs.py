"""Small Discogs API client.

- Auth with a personal access token (Discogs > Settings > Developers).
- Stays under the 60 requests/minute limit per token.
- Public data (releases, label/artist lists) is cached in SQLite and shared
  between everyone on the server, so friends with overlapping taste save each
  other API calls.
"""
import collections
import os
import threading
import time

import httpx

from . import db

BASE = "https://api.discogs.com"
USER_AGENT = "recordhole/0.1 +local"

RELEASE_TTL = 60 * 60 * 24 * 30   # release details rarely change
LIST_TTL = 60 * 60 * 24 * 7       # label/artist discographies

RETRY_WAIT = 1.5                  # seconds, grows with each retry

# Tests swap this for an httpx.MockTransport.
transport = None


class DiscogsError(Exception):
    pass


class _Limiter:
    """Sliding window: at most `limit` calls per 60s for one token."""

    def __init__(self, limit=None):
        self.limit = limit or int(os.environ.get("RECORDHOLE_RATE", "55"))
        self.calls = collections.deque()
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.time()
            while self.calls and now - self.calls[0] > 60:
                self.calls.popleft()
            if len(self.calls) >= self.limit:
                sleep_for = 60 - (now - self.calls[0]) + 0.2
                time.sleep(max(sleep_for, 0))
            self.calls.append(time.time())

    def backoff(self, remaining):
        # Server says we're nearly out: slow down.
        if remaining is not None and remaining < 3:
            time.sleep(3)


_limiters = {}
_limiters_lock = threading.Lock()


def _limiter(token):
    with _limiters_lock:
        if token not in _limiters:
            _limiters[token] = _Limiter()
        return _limiters[token]


class Discogs:
    def __init__(self, token):
        self.token = token
        self.client = httpx.Client(
            base_url=BASE,
            headers={"Authorization": f"Discogs token={token}", "User-Agent": USER_AGENT},
            timeout=30,
            transport=transport,
        )
        self.calls = 0
        self.cached = 0

    # -- plumbing -----------------------------------------------------------
    def _req(self, method, path, params=None, once=False):
        """once: don't repeat after a timeout or server error, for calls that would add something twice."""
        lim = _limiter(self.token)
        for attempt in range(4):
            lim.wait()
            self.calls += 1
            try:
                r = self.client.request(method, path, params=params)
            except httpx.TransportError as e:      # timeout or dropped connection: one hiccup shouldn't sink a long sync
                if once:
                    raise DiscogsError("Discogs didn't answer in time, so it may or may not have gone through. Check your Discogs collection before trying again.") from e
                if attempt >= 2:
                    raise DiscogsError(f"Couldn't reach Discogs ({type(e).__name__}). Try again in a minute.") from e
                time.sleep(RETRY_WAIT * (attempt + 1))
                continue
            if r.status_code >= 500 and attempt < 2 and not once:
                time.sleep(RETRY_WAIT * (attempt + 1))
                continue
            if r.status_code == 429:
                time.sleep(10 * (attempt + 1))
                continue
            rem = r.headers.get("X-Discogs-Ratelimit-Remaining")
            lim.backoff(int(rem) if rem and rem.isdigit() else None)
            if r.status_code == 404:
                return None
            if r.status_code == 401:
                raise DiscogsError("Discogs rejected the token (401). Check it in Discogs > Settings > Developers.")
            if r.status_code >= 400:
                raise DiscogsError(f"Discogs {r.status_code} on {path}: {r.text[:200]}")
            return r.json() if r.content else {}
        raise DiscogsError("Discogs kept rate-limiting; try again in a minute.")

    def get(self, path, params=None, cache_key=None, ttl=None):
        if cache_key:
            hit = db.cache_get(cache_key, ttl)
            if hit is not None:
                self.cached += 1
                return hit
        data = self._req("GET", path, params)
        if cache_key and data is not None:
            db.cache_put(cache_key, data)
        return data

    def _pages(self, path, key, per_page=100, max_pages=50):
        page = 1
        while True:
            data = self._req("GET", path, {"per_page": per_page, "page": page})
            if not data:
                return
            for item in data.get(key, []):
                yield item
            pages = data.get("pagination", {}).get("pages", 1)
            if page >= pages or page >= max_pages:
                return
            page += 1

    # -- account ------------------------------------------------------------
    def identity(self):
        return self._req("GET", "/oauth/identity")

    def folders(self, username):
        return (self._req("GET", f"/users/{username}/collection/folders") or {}).get("folders", [])

    def collection(self, username):
        return self._pages(f"/users/{username}/collection/folders/0/releases", "releases")

    def collection_value(self, username):
        try:
            return self._req("GET", f"/users/{username}/collection/value")
        except DiscogsError:
            return None   # only available for your own collection

    def wants(self, username):
        return self._pages(f"/users/{username}/wants", "wants")

    def add_want(self, username, release_id):
        return self._req("PUT", f"/users/{username}/wants/{release_id}")

    def remove_want(self, username, release_id):
        return self._req("DELETE", f"/users/{username}/wants/{release_id}")

    def add_to_collection(self, username, release_id):
        """Adds one copy to Uncategorized (folder 1). Returns its instance id, needed to take it back out."""
        got = self._req("POST", f"/users/{username}/collection/folders/1/releases/{release_id}", once=True)
        if not got:
            raise DiscogsError("Discogs couldn't find that release.")
        return got.get("instance_id")

    def remove_from_collection(self, username, release_id, instance_id):
        return self._req("DELETE", f"/users/{username}/collection/folders/1/releases/{release_id}/instances/{instance_id}")

    # -- public data (cached, shared) --------------------------------------
    def release(self, release_id, fetch=True):
        key = f"release:{release_id}"
        hit = db.cache_get(key, RELEASE_TTL)
        if hit is not None:
            self.cached += 1
            return hit
        if not fetch:
            return None
        return self.get(f"/releases/{release_id}", cache_key=key, ttl=RELEASE_TTL)

    def label_releases(self, label_id, page=1):
        return self.get(f"/labels/{label_id}/releases",
                        {"per_page": 100, "page": page, "sort": "year", "sort_order": "desc"},
                        cache_key=f"label:{label_id}:{page}", ttl=LIST_TTL)

    def artist_releases(self, artist_id, page=1):
        return self.get(f"/artists/{artist_id}/releases",
                        {"per_page": 100, "page": page, "sort": "year", "sort_order": "desc"},
                        cache_key=f"artist:{artist_id}:{page}", ttl=LIST_TTL)

    def master_versions(self, master_id):
        out, page = [], 1
        while page <= 3:   # up to 300 pressings
            data = self.get(f"/masters/{master_id}/versions", {"per_page": 100, "page": page},
                            cache_key=f"versions:{master_id}:{page}", ttl=LIST_TTL) or {}
            out += data.get("versions", [])
            if page >= data.get("pagination", {}).get("pages", 1):
                break
            page += 1
        return out

    def search(self, q, type_=None, page=1, per_page=50):
        params = {"q": q, "per_page": per_page, "page": page}
        if type_:
            params["type"] = type_
        return self.get("/database/search", params, cache_key=f"search:{type_}:{q.lower()}:{page}", ttl=60 * 60 * 24) or {}

    def entity(self, kind, eid):
        return self.get(f"/{kind}s/{eid}", cache_key=f"{kind}info:{eid}", ttl=LIST_TTL)
