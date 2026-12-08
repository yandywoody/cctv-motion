"""Network alarm devices (WT32-ETH01 / ESP32 "Alarm PoE" controller).

The device firmware exposes:
  GET /status                 -> JSON, no token
  GET /pulse?ms=N  (X-Token)  -> siren on for N ms, then off by itself
  GET /off         (X-Token)  -> siren off
  GET /beep        (X-Token)  -> short beep on the small buzzer (test)

The app only uses /pulse (never /on), so the siren always stops by itself even if
the server goes down mid-alarm.
"""
import logging
import threading
import time

import requests

from . import db

log = logging.getLogger("alarms")

TIMEOUT = 3          # seconds per HTTP call
POLL_EVERY = 15      # seconds between status checks
WARN_EVERY = 600     # at most one "alarm unreachable" Telegram warning per device per 10 min

STATUS: dict[int, dict] = {}   # alarm id -> {online, ringing, remaining_ms, ip, error, checked}
_last_warn: dict[int, float] = {}
_lock = threading.Lock()


def base_url(address: str) -> str:
    a = (address or "").strip().rstrip("/")
    if not a.startswith(("http://", "https://")):
        a = "http://" + a
    return a


def _call(alarm: dict, path: str, params=None, token=True):
    """Returns (ok, message, json_or_None)."""
    url = base_url(alarm["address"]) + path
    headers = {"X-Token": alarm.get("token", "")} if token else {}
    try:
        r = requests.get(url, params=params or {}, headers=headers, timeout=TIMEOUT)
    except requests.exceptions.ConnectTimeout:
        return False, "No response (timeout). Check the IP address, LAN cable/PoE, and that the server is on the same network.", None
    except requests.exceptions.ConnectionError:
        return False, "Cannot connect. Check the IP address and that the device is powered on.", None
    except Exception as e:  # noqa: BLE001
        return False, f"Error: {e}", None
    data = None
    try:
        data = r.json()
    except Exception:  # noqa: BLE001
        pass
    if r.status_code == 401:
        return False, "Wrong token. Make sure the token matches TOKEN in the device program.", data
    if not r.ok:
        return False, f"Device answered HTTP {r.status_code}.", data
    return True, "OK", data


def _remember(alarm_id, ok, msg, data):
    with _lock:
        prev = STATUS.get(alarm_id, {})
        st = {"online": ok, "error": "" if ok else msg, "checked": time.time(),
              "ringing": bool(data and data.get("alarm")) if ok else False,
              "remaining_ms": (data or {}).get("remaining_ms", 0) if ok else 0,
              "device": (data or {}).get("device", prev.get("device", "")),
              "ip": (data or {}).get("ip", prev.get("ip", ""))}
        STATUS[alarm_id] = st
    return st


# ---------------------------------------------------------------- actions
def check(alarm: dict):
    """Reachability (/status) + token check (/beep). Used by the Test Connection button."""
    ok, msg, data = _call(alarm, "/status", token=False)
    if not ok:
        return False, msg
    ok2, msg2, _ = _call(alarm, "/beep")
    if not ok2:
        return False, f"Device found ({(data or {}).get('device', '?')}, {(data or {}).get('ip', '')}), but: {msg2}"
    return True, f"Connected to {(data or {}).get('device', 'device')} ({(data or {}).get('ip', '')}). Token OK — the small buzzer beeped once."


def pulse(alarm: dict, seconds=None, source="app"):
    ms = int((seconds if seconds is not None else alarm.get("duration", 10)) * 1000)
    ok, msg, data = _call(alarm, "/pulse", {"ms": ms})
    if alarm.get("id"):
        _remember(alarm["id"], ok, msg, data)
    if ok:
        log.info("Alarm '%s' ON for %d ms (%s)", alarm["name"], ms, source)
    else:
        log.warning("Alarm '%s' failed: %s", alarm["name"], msg)
    return ok, msg


def stop(alarm: dict):
    ok, msg, data = _call(alarm, "/off")
    if alarm.get("id"):
        _remember(alarm["id"], ok, msg, data)
    return ok, msg


def stop_all():
    results = [(a["name"], *stop(a)) for a in db.list_alarms() if a["enabled"]]
    failed = [f"{n}: {m}" for n, ok, m in results if not ok]
    return not failed, ("Stopped." if not failed else "Some alarms could not be stopped — " + " | ".join(failed))


def _warn_telegram(alarm, msg, camera_name=None):
    now = time.time()
    if now - _last_warn.get(alarm["id"], 0) < WARN_EVERY:
        return
    _last_warn[alarm["id"]] = now
    from . import detector  # local import avoids a circular import

    s = db.get_settings()
    where = f"\nTriggered by camera: {camera_name}" if camera_name else ""
    text = f"⚠️ Alarm '{alarm['name']}' ({alarm['address']}) did not respond.\n{msg}{where}"
    # Send to every configured Telegram bot (multi-bot), falling back to
    # the legacy single-bot settings when no bot is assigned.
    targets = detector.telegram_targets({}, s)
    if targets:
        for token, chat_id, _name in targets:
            detector.send_telegram(token, chat_id, text)
    else:
        detector.send_telegram(s.get("telegram_token"), s.get("telegram_chat_id"), text)


def trigger_for_camera(cam: dict):
    """Called when a person event is recorded. Rings every enabled alarm linked to the camera."""
    ids = set(cam.get("alarms") or [])
    if not ids:
        return
    targets = [a for a in db.list_alarms() if a["id"] in ids and a["enabled"]]

    def run(a):
        ok, msg = pulse(a, source=f"camera {cam['name']}")
        if not ok:
            _warn_telegram(a, msg, cam["name"])

    for a in targets:
        threading.Thread(target=run, args=(a,), daemon=True, name=f"alarm-{a['id']}").start()


# ---------------------------------------------------------------- status polling
def poll_loop(stop_event: threading.Event):
    while not stop_event.is_set():
        try:
            alarms = db.list_alarms()
            known = {a["id"] for a in alarms}
            with _lock:
                for k in list(STATUS):
                    if k not in known:
                        STATUS.pop(k, None)
            for a in alarms:
                if not a["enabled"]:
                    continue
                ok, msg, data = _call(a, "/status", token=False)
                _remember(a["id"], ok, msg, data)
        except Exception:  # noqa: BLE001
            log.exception("alarm poll error")
        stop_event.wait(POLL_EVERY)


def statuses():
    with _lock:
        return {k: dict(v) for k, v in STATUS.items()}
