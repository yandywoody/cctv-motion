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

from . import db, detector

BASE_DIR = db.BASE_DIR
CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_CONFIG = {"host": "0.0.0.0", "port": 8000, "username": "admin", "password": "admin123"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


def load_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))
    cfg = {**DEFAULT_CONFIG, **json.loads(CONFIG_PATH.read_text())}
    return cfg


CONFIG = load_config()
_cleanup_stop = threading.Event()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    detector.MANAGER.sync()
    threading.Thread(target=detector.MODEL.get, daemon=True).start()  # load the model in the background
    threading.Thread(target=detector.cleanup_loop, args=(_cleanup_stop,), daemon=True).start()
    log.info("SERVER READY - open http://localhost:%s in your browser", CONFIG["port"])
    if os.environ.get("OPEN_BROWSER") == "1":
        import webbrowser

        threading.Timer(1.0, webbrowser.open, args=(f"http://localhost:{CONFIG['port']}",)).start()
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


class CameraPatch(BaseModel):
    name: str | None = None
    source: str | None = None
    enabled: bool | None = None
    zone: list[list[float]] | None = None
    conf: float | None = Field(None, ge=0.1, le=0.95)
    cooldown: int | None = Field(None, ge=0, le=3600)
    min_frames: int | None = Field(None, ge=1, le=20)
    notify: bool | None = None


class SourceIn(BaseModel):
    source: str


class SettingsIn(BaseModel):
    model: str | None = None
    telegram_token: str | None = None
    telegram_chat_id: str | None = None
    retention_days: int | None = Field(None, ge=1, le=365)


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


class TokenIn(BaseModel):
    token: str


@app.post("/api/settings/telegram-chats")
def telegram_chats(body: TokenIn):
    """Find chats (private/group) that have messaged the bot, so the Chat ID does not need to be looked up manually."""
    import requests

    token = body.token.strip()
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


# ---------------------------------------------------------------- web page
STATIC = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


def main():
    import uvicorn

    log.info("Dashboard: http://localhost:%s  (login: %s)", CONFIG["port"], CONFIG["username"])
    uvicorn.run(app, host=CONFIG["host"], port=int(CONFIG["port"]), log_level="warning")


if __name__ == "__main__":
    main()
