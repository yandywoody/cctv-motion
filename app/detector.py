"""Camera reader (webcam / RTSP CCTV) and person detection with YOLO.

Each camera runs 2 threads:
  - reader   : reads frames continuously (avoids RTSP buffer lag)
               and prepares the live view image.
  - detector : takes the newest frame, runs the AI, records events.
"""
import os

# RTSP over TCP is more stable than UDP; 5-second timeout.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;5000000|timeout;5000000")

import logging
import platform
import smtplib
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import cv2
import numpy as np
import requests

from . import db

log = logging.getLogger("detector")

PERSON_CLASS = 0  # "person" class in the COCO model
DISPLAY_FPS = 12
DISPLAY_MAX_W = 960
IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"


# ---------------------------------------------------------------- AI model
class ModelHolder:
    def __init__(self):
        self.lock = threading.Lock()
        self.model = None
        self.name = None
        self.error = None
        self._last_try = 0.0

    def get(self):
        wanted = db.get_settings().get("model", "yolo26s.pt")
        if self.model is not None and self.name == wanted:
            self.error = None
        if self.model is None or self.name != wanted:
            # After a failure, don't retry on every frame (wait 20 seconds)
            if self.error and time.time() - self._last_try < 20:
                return self.model
            with self.lock:
                if self.model is None or self.name != wanted:
                    self._last_try = time.time()
                    try:
                        from ultralytics import YOLO

                        log.info("Loading model %s ...", wanted)
                        path = Path(db.BASE_DIR / "models" / wanted)
                        m = YOLO(str(path) if path.exists() else wanted)
                        m.predict(np.zeros((320, 320, 3), np.uint8), verbose=False)  # warm-up
                        self.model, self.name, self.error = m, wanted, None
                        log.info("Model %s ready", wanted)
                    except BaseException as e:  # noqa: BLE001
                        msg = str(e)
                        hint = ""
                        if "dll" in msg.lower() or "WinError" in msg:
                            hint = " -> Install Microsoft Visual C++ Redistributable: https://aka.ms/vs/17/release/vc_redist.x64.exe then restart the app."
                        self.error = f"AI failed to load ({type(e).__name__}): {msg[:300]}{hint}"
                        log.exception("Failed to load model %s", wanted)
                        if self.model is not None:
                            return self.model  # keep using the previous model
                        return None
        return self.model

    def detect(self, frame, conf):
        model = self.get()
        if model is None:
            return None
        with self.lock:
            res = model.predict(frame, classes=[PERSON_CLASS], conf=conf, imgsz=640, verbose=False)[0]
        out = []
        for b in res.boxes:
            x1, y1, x2, y2 = (int(v) for v in b.xyxy[0].tolist())
            out.append((x1, y1, x2, y2, float(b.conf[0])))
        return out


MODEL = ModelHolder()


# ---------------------------------------------------------------- utilities
def open_capture(source: str):
    """Open a video source. '0', '1', ... = webcam; otherwise an RTSP/HTTP URL or a video file."""
    s = source.strip()
    if s.isdigit():
        idx = int(s)
        if IS_WINDOWS:
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
        elif IS_MAC:
            cap = cv2.VideoCapture(idx, cv2.CAP_AVFOUNDATION)
        else:
            cap = cv2.VideoCapture(idx)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    else:
        cap = cv2.VideoCapture(s, cv2.CAP_FFMPEG)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:  # noqa: BLE001
        pass
    return cap


def is_file_source(source: str):
    s = source.strip()
    return not s.isdigit() and "://" not in s


def test_source(source: str, timeout=12):
    """Try to open the source and grab 1 frame. Returns (ok, message, jpeg_bytes)."""
    result = {}

    def run():
        cap = open_capture(source)
        if not cap.isOpened():
            result["r"] = (False, "Cannot open the video source. Check the URL, username/password, and network.", None)
            return
        ok, frame = False, None
        for _ in range(30):
            ok, frame = cap.read()
            if ok and frame is not None:
                break
            time.sleep(0.1)
        cap.release()
        if not ok or frame is None:
            result["r"] = (False, "Connected, but no image was received.", None)
            return
        h, w = frame.shape[:2]
        jpg = cv2.imencode(".jpg", _shrink(frame), [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
        result["r"] = (True, f"Success. Resolution {w}x{h}.", jpg)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    return result.get("r", (False, f"Timed out after {timeout} seconds. The camera did not respond.", None))


def _shrink(frame):
    h, w = frame.shape[:2]
    if w > DISPLAY_MAX_W:
        s = DISPLAY_MAX_W / w
        frame = cv2.resize(frame, (DISPLAY_MAX_W, int(h * s)), interpolation=cv2.INTER_AREA)
    return frame


def _zone_pixels(zone, w, h):
    if not zone or len(zone) < 3:
        return None
    return np.array([[int(p[0] * w), int(p[1] * h)] for p in zone], np.int32)


def _draw(frame, boxes, zone_px, status_text=None):
    img = frame.copy()
    if zone_px is not None:
        overlay = img.copy()
        cv2.fillPoly(overlay, [zone_px], (0, 140, 255))
        img = cv2.addWeighted(overlay, 0.15, img, 0.85, 0)
        cv2.polylines(img, [zone_px], True, (0, 140, 255), 2)
    th = max(2, img.shape[1] // 500)
    for (x1, y1, x2, y2, c, inside) in boxes:
        color = (40, 200, 60) if inside else (160, 160, 160)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, th)
        label = f"person {int(c * 100)}%"
        fs = max(0.5, img.shape[1] / 1600)
        (tw, tht), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)
        cv2.rectangle(img, (x1, max(0, y1 - tht - 8)), (x1 + tw + 8, y1), color, -1)
        cv2.putText(img, label, (x1 + 4, y1 - 5), cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 255, 255), 1, cv2.LINE_AA)
    stamp = datetime.now().strftime("%d-%m-%Y %H:%M:%S")
    if status_text:
        stamp += "  " + status_text
    cv2.putText(img, stamp, (10, img.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, stamp, (10, img.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
    return img


def _placeholder(text):
    img = np.full((360, 640, 3), 30, np.uint8)
    cv2.putText(img, text, (20, 190), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2, cv2.LINE_AA)
    return cv2.imencode(".jpg", img)[1].tobytes()


def parse_chat_ids(chat_id):
    """Chat ID field may hold several IDs separated by commas, spaces or new lines."""
    import re

    return [c for c in re.split(r"[,\s;]+", str(chat_id or "").strip()) if c]


def _send_one(token, chat_id, caption, jpg_bytes):
    try:
        if jpg_bytes:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": chat_id, "caption": caption},
                files={"photo": ("detection.jpg", jpg_bytes, "image/jpeg")},
                timeout=15,
            )
        else:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data={"chat_id": chat_id, "text": caption},
                timeout=15,
            )
        if r.ok:
            return True, "sent"
        try:
            desc = r.json().get("description", r.text)
        except Exception:  # noqa: BLE001
            desc = r.text
        if "upgraded to a supergroup" in desc:
            desc += " -> the group's ID changed. Click Find Chat ID again and save the new ID."
        elif "chat not found" in desc:
            desc += " -> wrong ID, or the bot is not in that group yet."
        elif "kicked" in desc or "not a member" in desc:
            desc += " -> add the bot to the group again."
        return False, desc[:250]
    except Exception as e:  # noqa: BLE001
        return False, f"cannot reach Telegram ({e})"


def send_telegram(token, chat_id, caption, jpg_bytes=None):
    ids = parse_chat_ids(chat_id)
    if not token or not ids:
        return False, "Telegram Bot Token or Chat ID is not set."
    results = [(cid, *_send_one(token, cid, caption, jpg_bytes)) for cid in ids]
    failed = [f"{cid}: {msg}" for cid, ok, msg in results if not ok]
    if not failed:
        return True, f"Sent to {len(ids)} chat(s): {', '.join(ids)}."
    sent = len(ids) - len(failed)
    if failed:
        log.warning("Telegram send failed: %s", "; ".join(failed))
    return False, f"Sent to {sent} of {len(ids)} chat(s). Failed — " + " | ".join(failed)


def _truthy(v):
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def telegram_targets(cam, settings):
    """Telegram destinations for one camera.

    Returns a list of (token, chat_id, bot_name). Bots explicitly assigned
    to the camera win; if none are assigned, fall back to the legacy
    single-bot settings (telegram_token / telegram_chat_id) so an old
    setup keeps working. Each bot's chat_id may itself hold several
    comma-separated chat IDs -- send_telegram handles that.
    """
    targets = []
    assigned = set(cam.get("telegram_bot_ids") or [])
    if assigned:
        for bot in db.list_telegram_bots():
            if bot["id"] in assigned and bot.get("enabled") and bot.get("token") and bot.get("chat_id"):
                targets.append((bot["token"], bot["chat_id"], bot.get("name") or f"Bot {bot['id']}"))
        return targets
    token, chat_id = (settings.get("telegram_token") or "").strip(), (settings.get("telegram_chat_id") or "").strip()
    if token and chat_id:
        targets.append((token, chat_id, "Telegram"))
    else:
        # Legacy token exists but was already migrated to telegram_bots:
        # use every enabled bot as the fallback.
        for bot in db.list_telegram_bots():
            if bot.get("enabled") and bot.get("token") and bot.get("chat_id"):
                targets.append((bot["token"], bot["chat_id"], bot.get("name") or f"Bot {bot['id']}"))
    return targets


def parse_email_recipients(raw):
    """Split a comma/semicolon/space/newline separated recipient list, keep valid-looking addresses."""
    out = []
    for part in (raw or "").replace(";", ",").replace("\n", ",").replace(" ", ",").split(","):
        addr = part.strip()
        if addr and "@" in addr and "." in addr.split("@")[-1] and addr not in out:
            out.append(addr)
    return out


def send_email(settings, recipients, subject, body, jpg_bytes=None):
    """Send one email via the configured SMTP server. Returns (ok, message)."""
    host = (settings.get("smtp_host") or "").strip()
    sender = (settings.get("smtp_sender") or settings.get("smtp_user") or "").strip()
    if not host:
        return False, "SMTP host is not set."
    if not sender:
        return False, "Sender email is not set."
    if not recipients:
        return False, "No email recipient is set for this camera."
    try:
        port = int(settings.get("smtp_port") or 587)
    except ValueError:
        return False, "SMTP port is invalid."
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(body)
    if jpg_bytes:
        msg.add_attachment(jpg_bytes, maintype="image", subtype="jpeg", filename="detection.jpg")
    try:
        if _truthy(settings.get("smtp_use_ssl")):
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            server.ehlo()
            if _truthy(settings.get("smtp_use_tls")) and not _truthy(settings.get("smtp_use_ssl")):
                server.starttls()
                server.ehlo()
            user = (settings.get("smtp_user") or "").strip()
            password = settings.get("smtp_password") or ""
            if user and password:
                server.login(user, password)
            server.send_message(msg)
        return True, "Sent."
    except Exception as e:  # noqa: BLE001
        return False, f"Failed to send email: {e}"


def send_all_notifications(cam, caption, subject, jpg_bytes, settings):
    """Fan out one event to every configured channel for this camera.

    Runs in a background thread; one failing channel must not block the others.
    """
    for token, chat_id, name in telegram_targets(cam, settings):
        ok, msg = send_telegram(token, chat_id, caption, jpg_bytes)
        if not ok:
            log.warning("Telegram (%s) failed for camera %s: %s", name, cam.get("name"), msg)
    if cam.get("email_notify"):
        recipients = parse_email_recipients(cam.get("email_recipients") or "")
        if recipients:
            ok, msg = send_email(settings, recipients, subject, caption, jpg_bytes)
            if not ok:
                log.warning("Email failed for camera %s: %s", cam.get("name"), msg)


# ---------------------------------------------------------------- camera worker
class CameraWorker:
    def __init__(self, cam: dict):
        self.cam = cam
        self.stop_flag = threading.Event()
        self.frame = None
        self.frame_id = 0
        self.frame_lock = threading.Lock()
        self.jpeg = _placeholder("Connecting to camera...")
        self.boxes = []          # latest detections (marked inside/outside the zone)
        self.boxes_ts = 0.0
        self.connected = False
        self.last_error = ""
        self.read_fps = 0.0
        self.det_fps = 0.0
        self.persons_now = 0
        self.consecutive = 0
        self.last_event = 0.0
        self.events_today = 0
        self._threads = [
            threading.Thread(target=self._reader, daemon=True, name=f"reader-{cam['id']}"),
            threading.Thread(target=self._detector, daemon=True, name=f"detector-{cam['id']}"),
        ]

    def start(self):
        for t in self._threads:
            t.start()

    def stop(self):
        self.stop_flag.set()

    def status(self):
        return {
            "id": self.cam["id"],
            "connected": self.connected,
            "error": self.last_error or MODEL.error or "",
            "read_fps": round(self.read_fps, 1),
            "det_fps": round(self.det_fps, 1),
            "persons_now": self.persons_now,
            "model": MODEL.name,
        }

    # ---- thread 1: read camera + prepare live view
    def _reader(self):
        src = self.cam["source"]
        loop_file = is_file_source(src)
        while not self.stop_flag.is_set():
            cap = open_capture(src)
            if not cap.isOpened():
                self.connected = False
                self.last_error = "Cannot connect to the camera. Retrying..."
                self.jpeg = _placeholder("Camera not connected - retrying")
                cap.release()
                self.stop_flag.wait(5)
                continue
            self.connected, self.last_error = True, ""
            file_fps = cap.get(cv2.CAP_PROP_FPS) or 25 if loop_file else None
            n, t0, last_disp, fails = 0, time.time(), 0.0, 0
            while not self.stop_flag.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    if loop_file:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        continue
                    fails += 1
                    if fails > 50:
                        break
                    time.sleep(0.05)
                    continue
                fails = 0
                with self.frame_lock:
                    self.frame = frame
                    self.frame_id += 1
                n += 1
                now = time.time()
                if now - t0 >= 2:
                    self.read_fps = n / (now - t0)
                    n, t0 = 0, now
                if now - last_disp >= 1 / DISPLAY_FPS:
                    last_disp = now
                    self._render(frame)
                if loop_file:
                    time.sleep(1 / file_fps)
            cap.release()
            self.connected = False
            if not self.stop_flag.is_set():
                self.last_error = "Camera connection lost. Reconnecting..."
                self.jpeg = _placeholder("Connection lost - reconnecting")
                self.stop_flag.wait(3)

    def _render(self, frame):
        h, w = frame.shape[:2]
        zone_px = _zone_pixels(self.cam["zone"], w, h)
        boxes = self.boxes if time.time() - self.boxes_ts < 1.5 else []
        img = _shrink(_draw(frame, boxes, zone_px))
        self.jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()

    # ---- thread 2: AI detection + record events
    def _detector(self):
        last_id, n, t0 = -1, 0, time.time()
        while not self.stop_flag.is_set():
            with self.frame_lock:
                frame, fid = self.frame, self.frame_id
            if frame is None or fid == last_id:
                time.sleep(0.03)
                continue
            last_id = fid
            try:
                raw = MODEL.detect(frame, float(self.cam["conf"]))
            except Exception as e:  # noqa: BLE001
                self.last_error = f"Detection error: {e}"
                log.exception("detect error")
                time.sleep(1)
                continue
            if raw is None:  # AI model not ready / failed to load
                self.det_fps, self.persons_now = 0.0, 0
                time.sleep(1)
                continue
            self.last_error = ""
            h, w = frame.shape[:2]
            zone_px = _zone_pixels(self.cam["zone"], w, h)
            boxes = []
            for (x1, y1, x2, y2, c) in raw:
                foot = (float((x1 + x2) / 2), float(y2))  # foot point = bottom-center of the box
                inside = zone_px is None or cv2.pointPolygonTest(zone_px, foot, False) >= 0
                boxes.append((x1, y1, x2, y2, c, inside))
            self.boxes, self.boxes_ts = boxes, time.time()
            hits = [b for b in boxes if b[5]]
            self.persons_now = len(hits)
            self.consecutive = self.consecutive + 1 if hits else 0

            n += 1
            now = time.time()
            if now - t0 >= 2:
                self.det_fps = n / (now - t0)
                n, t0 = 0, now

            # Crowded detection (per camera): when enabled, an event is only
            # created -- and a notification / siren only triggered -- once at
            # least crowded_threshold people are in frame at the same time.
            # The live person count above is NOT gated, so the dashboard
            # still shows 1, 2, 3... people as they walk in.
            crowded = bool(self.cam.get("crowded_enabled"))
            threshold = int(self.cam.get("crowded_threshold") or 4)
            is_crowded = (len(hits) >= threshold) if crowded else True

            if (
                hits
                and is_crowded
                and self.consecutive >= int(self.cam["min_frames"])
                and now - self.last_event >= int(self.cam["cooldown"])
            ):
                self.last_event = now
                self._record_event(frame, boxes, zone_px, hits)

    def _record_event(self, frame, boxes, zone_px, hits):
        # Ring the linked network alarms first (fastest response), then save the event
        try:
            from . import alarms

            alarms.trigger_for_camera(self.cam)
        except Exception:  # noqa: BLE001
            log.exception("alarm trigger error")
        now = datetime.now()
        day_dir = db.SNAP_DIR / now.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        fname = f"cam{self.cam['id']}_{now.strftime('%H%M%S_%f')[:-3]}.jpg"
        img = _draw(frame, boxes, zone_px)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return
        jpg = buf.tobytes()
        (day_dir / fname).write_bytes(jpg)
        rel = f"{now.strftime('%Y-%m-%d')}/{fname}"
        max_conf = max(b[4] for b in hits)
        db.add_event(self.cam["id"], self.cam["name"], now.strftime("%Y-%m-%d %H:%M:%S"), len(hits), round(max_conf, 3), rel)
        log.info("Event: %s, %d person(s) (%.0f%%)", self.cam["name"], len(hits), max_conf * 100)

        if self.cam.get("notify"):
            s = db.get_settings()
            crowded = bool(self.cam.get("crowded_enabled"))
            threshold = int(self.cam.get("crowded_threshold") or 4)
            title = "👥 Crowded detected" if crowded else "🚨 Person detected"
            caption = (
                f"{title}\n"
                f"Camera: {self.cam['name']}\n"
                f"Time: {now.strftime('%d-%m-%Y %H:%M:%S')}\n"
                f"Count: {len(hits)} person(s) (confidence {int(max_conf * 100)}%)"
            )
            if crowded:
                caption += f"\nCrowded threshold: {threshold} person(s)"
            subject = f"[CCTV] {'Crowded' if crowded else 'Person detected'} - {self.cam['name']} ({len(hits)} orang)"
            # Snapshot of the camera dict: the worker's cam is replaced on sync.
            threading.Thread(
                target=send_all_notifications,
                args=(dict(self.cam), caption, subject, _jpeg_small(img), s),
                daemon=True,
            ).start()


def _jpeg_small(img):
    return cv2.imencode(".jpg", _shrink(img), [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


# ---------------------------------------------------------------- manager
class Manager:
    def __init__(self):
        self.workers: dict[int, CameraWorker] = {}
        self.lock = threading.Lock()

    def sync(self):
        """Sync running workers with the cameras stored in the database."""
        cams = {c["id"]: c for c in db.list_cameras() if c["enabled"]}
        with self.lock:
            for cid in list(self.workers):
                w = self.workers[cid]
                if cid not in cams or cams[cid]["source"] != w.cam["source"]:
                    w.stop()
                    del self.workers[cid]
                else:
                    w.cam = cams[cid]  # update zone/threshold without restarting
            for cid, cam in cams.items():
                if cid not in self.workers:
                    w = CameraWorker(cam)
                    self.workers[cid] = w
                    w.start()

    def get(self, cid):
        return self.workers.get(cid)

    def statuses(self):
        return {cid: w.status() for cid, w in self.workers.items()}

    def stop_all(self):
        for w in self.workers.values():
            w.stop()


MANAGER = Manager()


def cleanup_loop(stop: threading.Event):
    """Delete events & snapshots older than retention_days. Runs every 6 hours."""
    while not stop.is_set():
        try:
            days = int(db.get_settings().get("retention_days", "30") or 30)
            before = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
            for ev in db.old_events(before):
                p = db.SNAP_DIR / ev["snapshot"]
                if p.exists():
                    p.unlink()
            for d in db.SNAP_DIR.iterdir():
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
        except Exception:  # noqa: BLE001
            log.exception("cleanup error")
        stop.wait(6 * 3600)
