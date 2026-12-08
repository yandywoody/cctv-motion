"""Data storage (SQLite) for cameras, alarms, events, and settings."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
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
    # Legacy single-bot Telegram settings. Kept for backward compatibility;
    # new installs use the telegram_bots table (multi-bot), see below.
    "telegram_token": "",
    "telegram_chat_id": "",
    "retention_days": "30",
    # Email (SMTP) sender settings -- global, shared by all cameras.
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_sender": "",
    "smtp_use_tls": "1",
    "smtp_use_ssl": "0",
}


def _ensure_column(c, table, column, ddl):
    """Add a column to an existing table if it is not there yet (SQLite migration)."""
    cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


@contextmanager
def _conn():
    """Short-lived connection: always committed (or rolled back) and closed."""
    c = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


_settings_cache = {"t": 0.0, "v": None}


def init():
    with _lock, _conn() as c:
        c.execute("PRAGMA journal_mode=WAL")  # readers never block the writer (and vice versa)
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
                notify INTEGER NOT NULL DEFAULT 1,
                crowded_enabled INTEGER NOT NULL DEFAULT 0,
                crowded_threshold INTEGER NOT NULL DEFAULT 4,
                email_notify INTEGER NOT NULL DEFAULT 0,
                email_recipients TEXT NOT NULL DEFAULT '',
                telegram_bot_ids TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS telegram_bots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                token TEXT NOT NULL,
                chat_id TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1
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
            CREATE TABLE IF NOT EXISTS alarms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                address TEXT NOT NULL,
                token TEXT NOT NULL DEFAULT '',
                duration INTEGER NOT NULL DEFAULT 10,
                enabled INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        # upgrade older databases: link cameras to alarm devices
        cols = [r["name"] for r in c.execute("PRAGMA table_info(cameras)")]
        if "alarms" not in cols:
            c.execute("ALTER TABLE cameras ADD COLUMN alarms TEXT NOT NULL DEFAULT '[]'")
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        # --- migrations for databases created before crowded/email/multi-bot ---
        _ensure_column(c, "cameras", "crowded_enabled", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "cameras", "crowded_threshold", "INTEGER NOT NULL DEFAULT 4")
        _ensure_column(c, "cameras", "email_notify", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "cameras", "email_recipients", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "cameras", "telegram_bot_ids", "TEXT NOT NULL DEFAULT '[]'")
        # Migrate a legacy single Telegram bot into the multi-bot table once,
        # so an existing setup keeps working without re-entering the token.
        n_bots = c.execute("SELECT COUNT(*) FROM telegram_bots").fetchone()[0]
        if n_bots == 0:
            legacy = {r[0]: r[1] for r in c.execute(
                "SELECT key, value FROM settings WHERE key IN ('telegram_token', 'telegram_chat_id')")}
            if (legacy.get("telegram_token") or "").strip():
                c.execute(
                    "INSERT INTO telegram_bots(name, token, chat_id, enabled) VALUES (?, ?, ?, 1)",
                    ("Bot Utama", legacy["telegram_token"].strip(),
                     (legacy.get("telegram_chat_id") or "").strip()),
                )


def _cam_row(r):
    d = dict(r)
    d["zone"] = json.loads(d["zone"] or "[]")
    d["enabled"] = bool(d["enabled"])
    d["notify"] = bool(d["notify"])
    d["alarms"] = json.loads(d.get("alarms") or "[]")
    d["crowded_enabled"] = bool(d.get("crowded_enabled") or 0)
    d["crowded_threshold"] = int(d.get("crowded_threshold") or 4)
    d["email_notify"] = bool(d.get("email_notify") or 0)
    d["email_recipients"] = d.get("email_recipients") or ""
    try:
        d["telegram_bot_ids"] = json.loads(d.get("telegram_bot_ids") or "[]")
    except Exception:  # noqa: BLE001
        d["telegram_bot_ids"] = []
    return d


def list_cameras():
    with _lock, _conn() as c:
        return [_cam_row(r) for r in c.execute("SELECT * FROM cameras ORDER BY id")]


def get_camera(cam_id):
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM cameras WHERE id=?", (cam_id,)).fetchone()
        return _cam_row(r) if r else None


CAM_FIELDS = ("name", "source", "enabled", "zone", "conf", "cooldown", "min_frames", "notify", "alarms",
              "crowded_enabled", "crowded_threshold", "email_notify", "email_recipients", "telegram_bot_ids")


def _cam_values(data):
    out = {}
    for k in CAM_FIELDS:
        if k in data:
            v = data[k]
            if k in ("zone", "alarms", "telegram_bot_ids"):
                v = json.dumps(v or [])
            elif k in ("enabled", "notify", "crowded_enabled", "email_notify"):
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


# ---------------------------------------------------------------- Telegram bots (multi-account)
def _bot_row(r):
    d = dict(r)
    d["enabled"] = bool(d["enabled"])
    return d


def list_telegram_bots():
    with _lock, _conn() as c:
        return [_bot_row(r) for r in c.execute("SELECT * FROM telegram_bots ORDER BY id")]


def get_telegram_bot(bot_id):
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM telegram_bots WHERE id=?", (bot_id,)).fetchone()
        return _bot_row(r) if r else None


BOT_FIELDS = ("name", "token", "chat_id", "enabled")


def add_telegram_bot(data):
    vals = {k: (1 if v else 0) if k == "enabled" else v for k, v in data.items() if k in BOT_FIELDS}
    cols = ", ".join(vals)
    qs = ", ".join("?" for _ in vals)
    with _lock, _conn() as c:
        cur = c.execute(f"INSERT INTO telegram_bots({cols}) VALUES ({qs})", tuple(vals.values()))
        new_id = cur.lastrowid
    return get_telegram_bot(new_id)


def update_telegram_bot(bot_id, data):
    vals = {k: (1 if v else 0) if k == "enabled" else v for k, v in data.items() if k in BOT_FIELDS}
    if vals:
        sets = ", ".join(f"{k}=?" for k in vals)
        with _lock, _conn() as c:
            c.execute(f"UPDATE telegram_bots SET {sets} WHERE id=?", (*vals.values(), bot_id))
    return get_telegram_bot(bot_id)


def delete_telegram_bot(bot_id):
    with _lock, _conn() as c:
        c.execute("DELETE FROM telegram_bots WHERE id=?", (bot_id,))


# ---------------------------------------------------------------- alarm devices
ALARM_FIELDS = ("name", "address", "token", "duration", "enabled")


def _alarm_row(r):
    d = dict(r)
    d["enabled"] = bool(d["enabled"])
    return d


def list_alarms():
    with _lock, _conn() as c:
        return [_alarm_row(r) for r in c.execute("SELECT * FROM alarms ORDER BY id")]


def get_alarm(alarm_id):
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM alarms WHERE id=?", (alarm_id,)).fetchone()
        return _alarm_row(r) if r else None


def _alarm_values(data):
    out = {k: data[k] for k in ALARM_FIELDS if k in data}
    if "enabled" in out:
        out["enabled"] = 1 if out["enabled"] else 0
    return out


def add_alarm(data):
    vals = _alarm_values(data)
    with _lock, _conn() as c:
        cur = c.execute(f"INSERT INTO alarms({', '.join(vals)}) VALUES ({', '.join('?' for _ in vals)})", tuple(vals.values()))
        new_id = cur.lastrowid
    return get_alarm(new_id)


def update_alarm(alarm_id, data):
    vals = _alarm_values(data)
    if vals:
        with _lock, _conn() as c:
            c.execute(f"UPDATE alarms SET {', '.join(f'{k}=?' for k in vals)} WHERE id=?", (*vals.values(), alarm_id))
    return get_alarm(alarm_id)


def delete_alarm(alarm_id):
    with _lock, _conn() as c:
        c.execute("DELETE FROM alarms WHERE id=?", (alarm_id,))
        # unlink from cameras
        for r in c.execute("SELECT id, alarms FROM cameras").fetchall():
            ids = [i for i in json.loads(r["alarms"] or "[]") if i != alarm_id]
            c.execute("UPDATE cameras SET alarms=? WHERE id=?", (json.dumps(ids), r["id"]))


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
    # Cached for 2 s: the detector asks on every frame, no need to hit the database each time
    now = time.time()
    if _settings_cache["v"] is not None and now - _settings_cache["t"] < 2:
        return dict(_settings_cache["v"])
    with _lock, _conn() as c:
        v = {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM settings")}
    _settings_cache.update(t=now, v=v)
    return dict(v)


def set_settings(data):
    with _lock, _conn() as c:
        for k, v in data.items():
            if k in DEFAULT_SETTINGS:
                # Store booleans as "1"/"0" (not "True"/"False") so the
                # frontend and detector can parse them consistently.
                if isinstance(v, bool):
                    v = "1" if v else "0"
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, str(v)))
    _settings_cache["v"] = None
