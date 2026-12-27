"""SQLite storage. One file, safe to back up by copying."""
import json
import os
import sqlite3
import threading
import time

DB_PATH = os.environ.get("RECORDHOLE_DB", os.path.join(os.path.dirname(__file__), "..", "data", "recordhole.db"))

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  username TEXT NOT NULL,
  token TEXT NOT NULL,
  created_at REAL,
  last_sync REAL
);
CREATE TABLE IF NOT EXISTS items (
  user_id INTEGER, release_id INTEGER, kind TEXT, folder_id INTEGER, added TEXT,
  PRIMARY KEY (user_id, release_id, kind)
);
CREATE TABLE IF NOT EXISTS folders (
  user_id INTEGER, folder_id INTEGER, name TEXT, count INTEGER,
  PRIMARY KEY (user_id, folder_id)
);
CREATE TABLE IF NOT EXISTS cache (
  key TEXT PRIMARY KEY, json TEXT, fetched_at REAL
);
CREATE TABLE IF NOT EXISTS found (
  user_id INTEGER, release_id INTEGER, status TEXT, created_at REAL, summary TEXT,
  PRIMARY KEY (user_id, release_id)
);
CREATE TABLE IF NOT EXISTS dismissed (
  user_id INTEGER, release_id INTEGER, PRIMARY KEY (user_id, release_id)
);
CREATE TABLE IF NOT EXISTS shown (
  user_id INTEGER, release_id INTEGER, PRIMARY KEY (user_id, release_id)
);
CREATE TABLE IF NOT EXISTS digs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, params TEXT, results TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS digital (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, release_id INTEGER, track_position TEXT,
  track_title TEXT, track_artist TEXT, status TEXT DEFAULT 'want', created_at REAL, summary TEXT,
  UNIQUE (user_id, release_id, track_position)
);
CREATE TABLE IF NOT EXISTS track_meta (
  release_id INTEGER, position TEXT, bpm TEXT, mkey TEXT, PRIMARY KEY (release_id, position)
);
CREATE TABLE IF NOT EXISTS meta_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, release_id INTEGER, position TEXT, before TEXT, after TEXT,
  user_id INTEGER, created_at REAL, undone INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scan_miss (
  release_id INTEGER, position TEXT, at REAL, PRIMARY KEY (release_id, position)
);
CREATE TABLE IF NOT EXISTS dcrates (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS dcrate_items (
  crate_id INTEGER, item_id INTEGER, added_at REAL, PRIMARY KEY (crate_id, item_id)
);
CREATE TABLE IF NOT EXISTS user_prefs (
  user_id INTEGER, key TEXT, value TEXT, PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS sets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, notes TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS set_items (
  set_id INTEGER, release_id INTEGER, track_position TEXT, track_title TEXT, sort INTEGER, summary TEXT,
  PRIMARY KEY (set_id, release_id)
);
"""


def conn():
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.executescript(SCHEMA)
            cols = {r[1] for r in _conn.execute("PRAGMA table_info(set_items)")}
            for col in ("bpm", "mkey", "duration", "tags"):
                if col not in cols:
                    _conn.execute(f"ALTER TABLE set_items ADD COLUMN {col} TEXT")
            tm = {r[1] for r in _conn.execute("PRAGMA table_info(track_meta)")}
            for col, typ in (("bpm_src", "TEXT"), ("key_src", "TEXT"), ("bpm_ok", "INTEGER"), ("key_ok", "INTEGER"),
                             ("src_title", "TEXT"), ("src_url", "TEXT"), ("alt_bpm", "TEXT"), ("key_name", "TEXT"),
                             ("updated_by", "INTEGER"), ("updated_at", "REAL")):
                if col not in tm:
                    _conn.execute(f"ALTER TABLE track_meta ADD COLUMN {col} {typ}")
            dg = {r[1] for r in _conn.execute("PRAGMA table_info(digital)")}
            if "sort" not in dg:
                _conn.execute("ALTER TABLE digital ADD COLUMN sort REAL")
            if "pos" not in {r[1] for r in _conn.execute("PRAGMA table_info(dcrate_items)")}:
                _conn.execute("ALTER TABLE dcrate_items ADD COLUMN pos REAL")
            if "recco" not in {r[1] for r in _conn.execute("PRAGMA table_info(scan_miss)")}:
                _conn.execute("ALTER TABLE scan_miss ADD COLUMN recco INTEGER DEFAULT 0")     # 1 = ReccoBeats was asked too
            if "whole" not in dg:
                _conn.execute("ALTER TABLE digital ADD COLUMN whole INTEGER DEFAULT 0")
            for col in ("slsk_user", "slsk_file", "slsk_name", "slsk_size", "slsk_state", "slsk_pct", "slsk_at"):
                if col not in dg:
                    _conn.execute(f"ALTER TABLE digital ADD COLUMN {col} TEXT")
            if "name" not in {r[1] for r in _conn.execute("PRAGMA table_info(digs)")}:
                _conn.execute("ALTER TABLE digs ADD COLUMN name TEXT")
            if "master_bpm" not in {r[1] for r in _conn.execute("PRAGMA table_info(sets)")}:
                _conn.execute("ALTER TABLE sets ADD COLUMN master_bpm TEXT")
            _conn.commit()
        return _conn


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        with conn() as c:            # commits, or rolls back if it fails
            return c.execute(sql, args).lastrowid


def xmany(sql, rows):
    with _lock:
        with conn() as c:
            c.executemany(sql, rows)


def replace_rows(delete_sql, args, insert_sql, rows):
    """Swap a user's rows in one go: if the insert fails, the old rows stay."""
    with _lock:
        with conn() as c:
            c.execute(delete_sql, args)
            c.executemany(insert_sql, rows)


def cache_get(key, ttl=None):
    row = q1("SELECT json, fetched_at FROM cache WHERE key=?", (key,))
    if not row:
        return None
    if ttl is not None and time.time() - row["fetched_at"] > ttl:
        return None
    return json.loads(row["json"])


def cache_put(key, value):
    x("INSERT OR REPLACE INTO cache(key, json, fetched_at) VALUES (?,?,?)", (key, json.dumps(value), time.time()))
