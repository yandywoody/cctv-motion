"""Data storage (SQLite) for cameras, events, and settings."""
import json
import sqlite3
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SNAP_DIR = DATA_DIR / "snapshots"
DB_PATH = DATA_DIR / "app.db"

DATA_DIR.mkdir(exist_ok=True)
SNAP_DIR.mkdir(exist_ok=True)

_lock = threading.Lock()

DEFAULT_SETTINGS = {
    "model": "yolo26s.pt",          # yolo26n.pt = faster, yolo26s.pt = more accurate
    "telegram_token": "",
    "telegram_chat_id": "",
    "retention_days": "30",
}


def _conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS cameras (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                source TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                zone TEXT NOT NULL DEFAULT '[]',
                conf REAL NOT NULL DEFAULT 0.5,
                cooldown INTEGER NOT NULL DEFAULT 30,
                min_frames INTEGER NOT NULL DEFAULT 2,
                notify INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                camera_id INTEGER NOT NULL,
                camera_name TEXT NOT NULL,
                ts TEXT NOT NULL,
                persons INTEGER NOT NULL,
                max_conf REAL NOT NULL,
                snapshot TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))


def _cam_row(r):
    d = dict(r)
    d["zone"] = json.loads(d["zone"] or "[]")
    d["enabled"] = bool(d["enabled"])
    d["notify"] = bool(d["notify"])
    return d


def list_cameras():
    with _lock, _conn() as c:
        return [_cam_row(r) for r in c.execute("SELECT * FROM cameras ORDER BY id")]


def get_camera(cam_id):
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM cameras WHERE id=?", (cam_id,)).fetchone()
        return _cam_row(r) if r else None


CAM_FIELDS = ("name", "source", "enabled", "zone", "conf", "cooldown", "min_frames", "notify")


def _cam_values(data):
    out = {}
    for k in CAM_FIELDS:
        if k in data:
            v = data[k]
            if k == "zone":
                v = json.dumps(v or [])
            elif k in ("enabled", "notify"):
                v = 1 if v else 0
            out[k] = v
    return out


def add_camera(data):
    vals = _cam_values(data)
    cols = ", ".join(vals)
    qs = ", ".join("?" for _ in vals)
    with _lock, _conn() as c:
        cur = c.execute(f"INSERT INTO cameras({cols}) VALUES ({qs})", tuple(vals.values()))
        new_id = cur.lastrowid
    return get_camera(new_id)


def update_camera(cam_id, data):
    vals = _cam_values(data)
    if vals:
        sets = ", ".join(f"{k}=?" for k in vals)
        with _lock, _conn() as c:
            c.execute(f"UPDATE cameras SET {sets} WHERE id=?", (*vals.values(), cam_id))
    return get_camera(cam_id)


def delete_camera(cam_id):
    with _lock, _conn() as c:
        c.execute("DELETE FROM cameras WHERE id=?", (cam_id,))


def add_event(camera_id, camera_name, ts, persons, max_conf, snapshot):
    with _lock, _conn() as c:
        cur = c.execute(
            "INSERT INTO events(camera_id, camera_name, ts, persons, max_conf, snapshot) VALUES (?,?,?,?,?,?)",
            (camera_id, camera_name, ts, persons, max_conf, snapshot),
        )
        return cur.lastrowid


def list_events(camera_id=None, date=None, limit=100, offset=0, after_id=None):
    q = "SELECT * FROM events WHERE 1=1"
    args = []
    if camera_id:
        q += " AND camera_id=?"
        args.append(camera_id)
    if date:
        q += " AND ts LIKE ?"
        args.append(f"{date}%")
    if after_id:
        q += " AND id>?"
        args.append(after_id)
    q += " ORDER BY id DESC LIMIT ? OFFSET ?"
    args += [limit, offset]
    with _lock, _conn() as c:
        return [dict(r) for r in c.execute(q, args)]


def count_events(camera_id=None, date=None):
    q = "SELECT COUNT(*) FROM events WHERE 1=1"
    args = []
    if camera_id:
        q += " AND camera_id=?"
        args.append(camera_id)
    if date:
        q += " AND ts LIKE ?"
        args.append(f"{date}%")
    with _lock, _conn() as c:
        return c.execute(q, args).fetchone()[0]


def old_events(before_ts):
    with _lock, _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT id, snapshot FROM events WHERE ts < ?", (before_ts,))]
        c.execute("DELETE FROM events WHERE ts < ?", (before_ts,))
        return rows


def get_settings():
    with _lock, _conn() as c:
        return {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM settings")}


def set_settings(data):
    with _lock, _conn() as c:
        for k, v in data.items():
            if k in DEFAULT_SETTINGS:
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, str(v)))
