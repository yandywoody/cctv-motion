# CCTV Person Detection — Installation & User Guide

A web application that detects **people** from a webcam or CCTV camera (RTSP) using AI (YOLO).
Animals, vehicles, leaves, shadows, and other objects are ignored.

## Features
- **Live view** with person bounding boxes, people count, and connection status
- **Camera management** from the browser: laptop webcam, Hikvision, Dahua, or any RTSP URL, with a *Test Connection* button
- **Detection zones**: draw the area to monitor (e.g. only the warehouse yard); people outside the zone are ignored
- **False-alarm reduction**: confidence threshold, consecutive-frame confirmation, and notification interval
- **Event history** with photos, filterable by camera and date
- **Telegram notifications** with photos
- Automatic cleanup of old history (default 30 days)

## Requirements
- Windows 10/11 or Windows Server, 64-bit
- 4-core CPU, 8 GB RAM (enough for 1–2 cameras, no graphics card needed)
- Python 3.10–3.14 (3.12 recommended): https://www.python.org/downloads/windows/
  During setup, **tick "Add python.exe to PATH"**
- Microsoft Visual C++ Redistributable: https://aka.ms/vs/17/release/vc_redist.x64.exe
- Internet access during installation (about 1 GB of libraries)

## Installation
1. Extract the `cctv-detect` folder, e.g. to `C:\cctv-detect`.
2. Double-click **`1_install.bat`** and wait for "INSTALL COMPLETE".
3. Double-click **`2_start.bat`**. Wait for "SERVER READY"; the browser opens `http://localhost:8000`.
4. Log in with **admin / admin123**. Change the password in `config.json`, then restart the app.

## Quick test with a laptop camera
1. Open **Cameras** → **+ Add Camera**.
2. Source type: **Laptop / USB webcam**, number `0`.
3. Click **Test Connection**. If an image appears, click **Save**.
4. Open **Live** and walk in front of the camera.

## Connecting a CCTV camera
1. Make sure the server can reach the camera: open CMD and run `ping 192.168.x.x` (camera/NVR IP).
2. **+ Add Camera** → choose **Hikvision**, **Dahua**, or **Other RTSP / HTTP URL** → fill in the details.
   Use the **substream** to keep CPU usage low.
3. **Test Connection** → **Save**.
4. (Optional) click **Zone** to draw the monitored area.

Common RTSP URL formats:
| Brand | URL |
|---|---|
| Hikvision | `rtsp://user:pass@IP:554/Streaming/Channels/102` (channel 1, substream) |
| Dahua | `rtsp://user:pass@IP:554/cam/realmonitor?channel=1&subtype=1` |
| Vivotek | `rtsp://user:pass@IP:554/live1s2.sdp` (stream 2; `live1s1.sdp` = stream 1) |
| EZVIZ | `rtsp://admin:VERIFICATION_CODE@IP:554/h264/ch1/sub/av_stream` |
| Others | Check the camera manual or use ONVIF Device Manager |

**Special characters in passwords** must be encoded in the URL:
`@` → `%40`, `#` → `%23`, `:` → `%3A`, `/` → `%2F`, `?` → `%3F`, `%` → `%25`, `&` → `%26`, space → `%20`.
Example: password `P@ss` → `rtsp://admin:P%40ss@192.168.1.64:554/live1s2.sdp`

Tip: if the connection fails, try the same URL in VLC (Media → Open Network Stream). If VLC also fails, the problem is the camera or network, not the app.

## Accuracy settings
| Setting | Recommended | Effect |
|---|---|---|
| AI model | Accurate (yolo26s) | "Fast" for weak CPUs or many cameras, "Most accurate" for strong CPUs |
| Confidence threshold | 50–60% | Raise it if there are false alarms; lower it (30–40%) if people are missed |
| Confirmation frames | 2–3 | Raise it to suppress brief false alarms |
| Notification interval | 30–60 seconds | Prevents repeated notifications |

Ideal camera placement: 2.5–3.5 m high, angled (not straight down), with people at least ~60 pixels tall in the image. Fisheye (360°, top-down) cameras give noticeably lower accuracy.

## Telegram notifications
1. In Telegram, open **@BotFather** → `/newbot` → copy the **token**.
2. Open the new bot, press **START**, and send any message (or add the bot to a group and send a message there).
3. **Settings** → paste the token → **Find Chat ID** → choose the chat → **Save** → **Send test**.

The server needs internet access to `api.telegram.org`.

## Start automatically when the server restarts
Right-click **`3_autostart_windows.bat`** → **Run as administrator**.
The app runs in the background every time Windows starts, and port 8000 is opened in the firewall.
Access it from other PCs on the same network: `http://SERVER-IP:8000`.

> Note: in autostart mode the app runs as a system service, so a **laptop webcam usually cannot be used**. CCTV/RTSP cameras work normally. For webcam tests, use `2_start.bat`.

## Data locations
- `data/app.db`: camera, event, and settings database
- `data/snapshots/`: event photos, one folder per date
- `data/server.log`: log when running via autostart
- `config.json`: port, login username and password

## Troubleshooting
| Problem | Solution |
|---|---|
| Browser shows "can't be reached" | Wait for "SERVER READY" in the black window, then refresh |
| "Cannot open the video source" | Check IP, username/password, port 554, special characters in the password; try the URL in VLC |
| Live view shows "loading AI model…" or "AI failed to load" | Install the Visual C++ Redistributable (link above) and restart the app |
| Webcam does not open | Close other apps using the camera (Zoom, Teams). Check Windows Settings → Privacy → Camera |
| Choppy live view | Use the substream, or choose the "Fast" model |
| Cannot access from other PCs | Run `3_autostart_windows.bat` as administrator (opens the firewall); find the server IP with `ipconfig` |
| Telegram not sending | The server needs internet; check token/Chat ID; make sure you have messaged the bot |
