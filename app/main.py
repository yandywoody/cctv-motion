"""Web server: API + dashboard. Run: python -m app.main"""
import asyncio
import base64
import json
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alarms, db, detector

BASE_DIR = db.BASE_DIR
CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_CONFIG = {"host": "0.0.0.0", "port": 8000, "username": "admin", "password": "admin123", "https": False}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


def load_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))
    cfg = {**DEFAULT_CONFIG, **json.loads(CONFIG_PATH.read_text())}
    return cfg


CONFIG = load_config()
SCHEME = "https" if CONFIG.get("https") else "http"
_cleanup_stop = threading.Event()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    detector.MANAGER.sync()
    threading.Thread(target=detector.MODEL.get, daemon=True).start()  # load the model in the background
    threading.Thread(target=detector.cleanup_loop, args=(_cleanup_stop,), daemon=True).start()
    threading.Thread(target=alarms.poll_loop, args=(_cleanup_stop,), daemon=True).start()
    log.info("SERVER READY - open %s://localhost:%s in your browser", SCHEME, CONFIG["port"])
    if os.environ.get("OPEN_BROWSER") == "1":
        import webbrowser

        threading.Timer(1.0, webbrowser.open, args=(f"{SCHEME}://localhost:{CONFIG['port']}",)).start()
    yield
    _cleanup_stop.set()
    detector.MANAGER.stop_all()


app = FastAPI(title="CCTV Person Detection", lifespan=lifespan)


# ---------------------------------------------------------------- simple login (HTTP Basic)
@app.middleware("http")
async def basic_auth(request: Request, call_next):
    user, pw = CONFIG.get("username"), CONFIG.get("password")
    if user and pw:
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                u, _, p = base64.b64decode(header[6:]).decode().partition(":")
                ok = secrets.compare_digest(u, user) and secrets.compare_digest(p, pw)
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            return Response("Login required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="CCTV"'})
    return await call_next(request)


# ---------------------------------------------------------------- data models
class CameraIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1)
    enabled: bool = True
    zone: list[list[float]] = []
    conf: float = Field(0.5, ge=0.1, le=0.95)
    cooldown: int = Field(30, ge=0, le=3600)
    min_frames: int = Field(2, ge=1, le=20)
    notify: bool = True
    alarms: list[int] = []
    # Crowded detection: only notify/record (and ring the siren) when
    # >= threshold people are in frame at the same time.
    crowded_enabled: bool = False
    crowded_threshold: int = Field(4, ge=2, le=50)
    # Email notification for this camera (SMTP sender is global, in Settings).
    email_notify: bool = False
    email_recipients: str = ""
    # Telegram bots for this camera (ids from /api/telegram-bots).
    # Empty = fall back to the legacy global bot / all enabled bots.
    telegram_bot_ids: list[int] = []


class CameraPatch(BaseModel):
    name: str | None = None
    source: str | None = None
    enabled: bool | None = None
    zone: list[list[float]] | None = None
    conf: float | None = Field(None, ge=0.1, le=0.95)
    cooldown: int | None = Field(None, ge=0, le=3600)
    min_frames: int | None = Field(None, ge=1, le=20)
    notify: bool | None = None
    alarms: list[int] | None = None
    crowded_enabled: bool | None = None
    crowded_threshold: int | None = Field(None, ge=2, le=50)
    email_notify: bool | None = None
    email_recipients: str | None = None
    telegram_bot_ids: list[int] | None = None


class SourceIn(BaseModel):
    source: str


class SettingsIn(BaseModel):
    model: str | None = None
    telegram_token: str | None = None
    telegram_chat_id: str | None = None
    retention_days: int | None = Field(None, ge=1, le=365)
    # Email (SMTP) sender settings.
    smtp_host: str | None = None
    smtp_port: int | None = Field(None, ge=1, le=65535)
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_sender: str | None = None
    smtp_use_tls: bool | None = None
    smtp_use_ssl: bool | None = None


class TelegramBotIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    token: str = Field(min_length=1)
    chat_id: str = ""
    enabled: bool = True


class TelegramBotPatch(BaseModel):
    name: str | None = None
    token: str | None = None
    chat_id: str | None = None
    enabled: bool | None = None


class EmailTestIn(BaseModel):
    to: str | None = None


# ---------------------------------------------------------------- cameras
@app.get("/api/cameras")
def cameras():
    st = detector.MANAGER.statuses()
    out = []
    for c in db.list_cameras():
        c["status"] = st.get(c["id"], {"connected": False, "error": "Nonaktif" if not c["enabled"] else ""})
        out.append(c)
    return out


@app.post("/api/cameras")
def add_camera(cam: CameraIn):
    c = db.add_camera(cam.model_dump())
    detector.MANAGER.sync()
    return c


@app.patch("/api/cameras/{cid}")
def update_camera(cid: int, cam: CameraPatch):
    if not db.get_camera(cid):
        raise HTTPException(404, "Camera not found")
    c = db.update_camera(cid, cam.model_dump(exclude_none=True))
    detector.MANAGER.sync()
    return c


@app.delete("/api/cameras/{cid}")
def delete_camera(cid: int):
    db.delete_camera(cid)
    detector.MANAGER.sync()
    return {"ok": True}


@app.post("/api/test-source")
async def test_source(body: SourceIn):
    ok, msg, jpg = await asyncio.to_thread(detector.test_source, body.source)
    return {"ok": ok, "message": msg, "image": ("data:image/jpeg;base64," + base64.b64encode(jpg).decode()) if jpg else None}


@app.get("/api/cameras/{cid}/frame.jpg")
def frame(cid: int):
    w = detector.MANAGER.get(cid)
    if not w:
        raise HTTPException(404, "Camera is not active")
    return Response(w.jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/cameras/{cid}/stream")
async def stream(cid: int, request: Request):
    w = detector.MANAGER.get(cid)
    if not w:
        raise HTTPException(404, "Camera is not active")

    async def gen():
        last = None
        while not await request.is_disconnected():
            cur = detector.MANAGER.get(cid)
            if cur is None:
                break
            jpg = cur.jpeg
            if jpg is not last:
                last = jpg
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(1 / detector.DISPLAY_FPS)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- alarm devices
class AlarmIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    address: str = Field(min_length=1, max_length=200)
    token: str = ""
    duration: int = Field(10, ge=1, le=120)
    enabled: bool = True


class AlarmPatch(BaseModel):
    name: str | None = None
    address: str | None = None
    token: str | None = None
    duration: int | None = Field(None, ge=1, le=120)
    enabled: bool | None = None


class AlarmCheckIn(BaseModel):
    address: str
    token: str = ""


@app.get("/api/alarms")
def list_alarms():
    st = alarms.statuses()
    out = []
    for a in db.list_alarms():
        a["status"] = st.get(a["id"], {"online": None, "error": "" if a["enabled"] else "Disabled"})
        out.append(a)
    return out


@app.post("/api/alarms")
def add_alarm(body: AlarmIn):
    return db.add_alarm(body.model_dump())


@app.patch("/api/alarms/{aid}")
def update_alarm(aid: int, body: AlarmPatch):
    if not db.get_alarm(aid):
        raise HTTPException(404, "Alarm not found")
    a = db.update_alarm(aid, body.model_dump(exclude_none=True))
    detector.MANAGER.sync()
    return a


@app.delete("/api/alarms/{aid}")
def delete_alarm(aid: int):
    db.delete_alarm(aid)
    detector.MANAGER.sync()  # cameras pick up the unlinked alarm list
    return {"ok": True}


@app.post("/api/alarms/check")
def check_alarm(body: AlarmCheckIn):
    ok, msg = alarms.check({"name": "test", "address": body.address, "token": body.token})
    return {"ok": ok, "message": msg}


@app.post("/api/alarms/{aid}/test")
def test_alarm(aid: int, seconds: int = 3):
    a = db.get_alarm(aid)
    if not a:
        raise HTTPException(404, "Alarm not found")
    ok, msg = alarms.pulse(a, seconds=max(1, min(seconds, 30)), source="test button")
    return {"ok": ok, "message": f"Siren on for {seconds} seconds." if ok else msg}


@app.post("/api/alarms/{aid}/off")
def stop_alarm(aid: int):
    a = db.get_alarm(aid)
    if not a:
        raise HTTPException(404, "Alarm not found")
    ok, msg = alarms.stop(a)
    return {"ok": ok, "message": "Stopped." if ok else msg}


@app.post("/api/alarms/off-all")
def stop_all_alarms():
    ok, msg = alarms.stop_all()
    return {"ok": ok, "message": msg}


# ---------------------------------------------------------------- events
@app.get("/api/events")
def events(camera_id: int | None = None, date: str | None = None, limit: int = 60, offset: int = 0, after_id: int | None = None):
    return {
        "items": db.list_events(camera_id, date, min(limit, 500), offset, after_id),
        "total": db.count_events(camera_id, date),
    }


@app.get("/snapshots/{day}/{name}")
def snapshot(day: str, name: str):
    p = (db.SNAP_DIR / day / name).resolve()
    if db.SNAP_DIR.resolve() not in p.parents or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg")


# ---------------------------------------------------------------- settings
@app.get("/api/settings")
def get_settings():
    s = db.get_settings()
    s["model_loaded"] = detector.MODEL.name
    s["model_error"] = detector.MODEL.error
    return s


@app.post("/api/settings")
def set_settings(body: SettingsIn):
    db.set_settings(body.model_dump(exclude_none=True))
    if body.model:
        threading.Thread(target=detector.MODEL.get, daemon=True).start()
    return get_settings()


@app.post("/api/settings/test-telegram")
def test_telegram():
    s = db.get_settings()
    ok, msg = detector.send_telegram(s.get("telegram_token"), s.get("telegram_chat_id"),
                                     "✅ Test notification from CCTV Person Detection succeeded.")
    return JSONResponse({"ok": ok, "message": msg})


@app.post("/api/settings/test-email")
def test_email(body: EmailTestIn | None = None):
    """Send a test email using the saved SMTP settings.

    Recipient: the `to` given in the request, else the sender address,
    else the SMTP login -- so the button works even before any camera
    has recipients configured.
    """
    s = db.get_settings()
    to = (body.to.strip() if body and body.to else "") or (s.get("smtp_sender") or "").strip() or (s.get("smtp_user") or "").strip()
    if not to:
        return JSONResponse({"ok": False, "message": "Enter a test recipient email, or fill in the sender email first."})
    ok, msg = detector.send_email(
        s, [to], "[CCTV] Test email notification",
        "✅ Test email from CCTV Person Detection succeeded.\n\nIf you received this, the SMTP sender settings are correct.",
    )
    return JSONResponse({"ok": ok, "message": msg})


class TokenIn(BaseModel):
    token: str


def _find_telegram_chats(token):
    """Shared logic for /telegram-chats: list chats that messaged this bot."""
    import requests

    token = (token or "").strip()
    if not token:
        return {"ok": False, "message": "Enter the Bot Token first.", "chats": []}
    try:
        me = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10).json()
        if not me.get("ok"):
            return {"ok": False, "message": "Invalid token. Copy the token again from @BotFather.", "chats": []}
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=10).json()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": f"Cannot reach Telegram. Check the server's internet connection. ({e})", "chats": []}
    if not r.get("ok"):
        return {"ok": False, "message": f"Telegram rejected the request: {r.get('description', '')}", "chats": []}
    chats = {}
    for u in r.get("result", []):
        for key in ("message", "channel_post", "my_chat_member", "edited_message"):
            ch = (u.get(key) or {}).get("chat")
            if ch:
                name = ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) or ch.get("username") or ""
                chats[ch["id"]] = {"id": str(ch["id"]), "name": name, "type": ch.get("type", "")}
    bot = me["result"].get("username", "")
    if not chats:
        return {"ok": False, "bot": bot,
                "message": f"No chats yet. Open Telegram, find @{bot}, press START and send any message (or add the bot to a group and send a message there). Then click this button again.",
                "chats": []}
    return {"ok": True, "bot": bot, "message": f"Bot @{bot} found. Choose where to send notifications:", "chats": list(chats.values())}


@app.post("/api/settings/telegram-chats")
def telegram_chats(body: TokenIn):
    """Find chats (private/group) that have messaged the bot, so the Chat ID does not need to be looked up manually."""
    return _find_telegram_chats(body.token)


# ---------------------------------------------------------------- Telegram bots (multi-account)
@app.get("/api/telegram-bots")
def list_telegram_bots():
    return db.list_telegram_bots()


@app.post("/api/telegram-bots")
def add_telegram_bot(bot: TelegramBotIn):
    return db.add_telegram_bot(bot.model_dump())


@app.patch("/api/telegram-bots/{bid}")
def update_telegram_bot(bid: int, bot: TelegramBotPatch):
    if not db.get_telegram_bot(bid):
        raise HTTPException(404, "Telegram bot not found")
    return db.update_telegram_bot(bid, bot.model_dump(exclude_none=True))


@app.delete("/api/telegram-bots/{bid}")
def delete_telegram_bot(bid: int):
    if not db.get_telegram_bot(bid):
        raise HTTPException(404, "Telegram bot not found")
    db.delete_telegram_bot(bid)
    return {"ok": True}


@app.post("/api/telegram-bots/{bid}/test")
def test_telegram_bot(bid: int):
    bot = db.get_telegram_bot(bid)
    if not bot:
        raise HTTPException(404, "Telegram bot not found")
    ok, msg = detector.send_telegram(bot.get("token"), bot.get("chat_id"),
                                     f"✅ Test notification from CCTV Person Detection ({bot.get('name')}).")
    return JSONResponse({"ok": ok, "message": msg})


@app.post("/api/telegram-bots/{bid}/chats")
def telegram_bot_chats(bid: int):
    bot = db.get_telegram_bot(bid)
    if not bot:
        raise HTTPException(404, "Telegram bot not found")
    return _find_telegram_chats(bot.get("token"))


# ---------------------------------------------------------------- web page
STATIC = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


def main():
    import uvicorn

    ssl_args = {}
    if CONFIG.get("https"):
        from .certs import ensure_certificate

        cert, key = ensure_certificate(CONFIG.get("ssl_cert"), CONFIG.get("ssl_key"))
        ssl_args = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
        log.info("HTTPS enabled (certificate: %s)", cert)
    log.info("Dashboard: %s://localhost:%s  (login: %s)", SCHEME, CONFIG["port"], CONFIG["username"])
    uvicorn.run(app, host=CONFIG["host"], port=int(CONFIG["port"]), log_level="warning", **ssl_args)


if __name__ == "__main__":
    main()
