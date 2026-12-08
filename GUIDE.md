# CCTV Person Detection — Installation & User Guide

A web application that detects **people** from a webcam or CCTV camera (RTSP) using AI (YOLO).
Animals, vehicles, leaves, shadows, and other objects are ignored.

## Features
- **Live view** with person bounding boxes, people count, and connection status
- **Camera management** from the browser: laptop webcam, Hikvision, Dahua, or any RTSP URL, with a *Test Connection* button
- **Detection zones**: draw the area to monitor (e.g. only the warehouse yard); people outside the zone are ignored
- **False-alarm reduction**: confidence threshold, consecutive-frame confirmation, and notification interval
- **Event history** with photos, filterable by camera and date
- **Telegram notifications** with photos — multiple bots, each camera chooses its own bot(s); one bot can also notify several chats
- **Email notifications** with photos (SMTP sender, per-camera recipients)
- **Crowded detection** per camera: only notify (and ring the siren) when N people are in frame at once (default 4)
- **Network siren alarms** (Alarm PoE controller, WT32-ETH01): ring automatically when a person is detected
- Automatic cleanup of old history (default 30 days)

## Requirements
- **Windows** 10/11 or Windows Server 64-bit, **or macOS** 12 (Monterey) or newer (Apple Silicon M1–M4 or Intel)
- 4-core CPU, 8 GB RAM (enough for 1–2 cameras, no graphics card needed)
- Python 3.10–3.14 (3.12 recommended)
  - Windows: https://www.python.org/downloads/windows/ — during setup, **tick "Add python.exe to PATH"**
  - macOS: https://www.python.org/downloads/macos/
- Windows only: Microsoft Visual C++ Redistributable: https://aka.ms/vs/17/release/vc_redist.x64.exe
- Internet access during installation (about 1 GB of libraries)

## Installation on Windows
1. Extract the `cctv-detect` folder, e.g. to `C:\cctv-detect`.
2. Double-click **`1_install.bat`** and wait for "INSTALL COMPLETE".
3. Double-click **`2_start.bat`**. Wait for "SERVER READY"; the browser opens `http://localhost:8000`.
4. Log in with **admin / admin123**. Change the password in `config.json`, then restart the app.

## Installation on macOS
1. Install Python 3.12 from python.org (open the downloaded .pkg and follow the steps).
2. Extract the zip, e.g. to your **Documents** folder.
3. **Right-click `1_install_mac.command` → Open → Open.** (The first time, macOS blocks files downloaded from the internet; right-click → Open allows it. If it still refuses: System Settings → Privacy & Security → scroll down → **Open Anyway**.) Wait for "INSTALL COMPLETE".
4. Double-click **`2_start_mac.command`**. Wait for "SERVER READY"; the browser opens `http://localhost:8000`.
5. Log in with **admin / admin123**. Change the password in `config.json` (open with TextEdit), then restart the app.
6. Using the Mac's built-in camera: the first time, macOS asks whether **Terminal** may use the camera → click **Allow**. If you clicked Don't Allow: System Settings → Privacy & Security → **Camera** → turn on **Terminal**, then restart the app.
7. Autostart when you log in: right-click **`3_autostart_mac.command`** → Open. To remove it later, run `./3_autostart_mac.command remove` in Terminal from the app folder.

If "Permission denied" appears, open Terminal in the app folder and run: `chmod +x *.command`

## Quick test with a laptop camera
1. Open **Cameras** → **+ Add Camera**.
2. Source type: **Laptop / USB webcam**, number `0`.
3. Click **Test Connection**. If an image appears, click **Save**.
4. Open **Live** and walk in front of the camera.

## Connecting a CCTV camera
1. Make sure the server can reach the camera: open CMD (Windows) or Terminal (Mac) and run `ping 192.168.x.x` (camera/NVR IP).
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

## Crowded detection (per camera)
1. Open **Cameras** → **Edit** a camera (or add a new one).
2. Tick **Only notify when crowded** and set **People counted as crowded** (default **4**, range 2–50).
3. Save.

While this is on, the camera still shows the live person count (1, 2, 3…), but **no event is recorded, no notification is sent, and no siren rings** until at least that many people are in frame at the same time. When it triggers, the notification says “Crowded detected” and includes the threshold. Turn the checkbox off to go back to notifying on 1 person.

## Telegram notifications (multi-bot)
You can add as many bots as you like, and each camera can use different bot(s).

1. In Telegram, open **@BotFather** → `/newbot` → copy the **token**.
2. Open the new bot, press **START**, and send any message (or add the bot to a group and send a message there).
3. **Settings** → **Telegram Accounts (Multi Bot)** → enter a name and the token → **Find Chat ID** → choose a chat → **Save bot** → **Send test**.
4. Repeat for each additional bot.
5. Open **Cameras** → **Edit** a camera → tick the bot(s) under **Notification channels for this camera**. Leave all unticked to use the default bot(s).

To notify several chats with one bot (e.g. you + a group), click each chat when choosing the Chat ID; IDs are added separated by commas. Group IDs start with `-`.

The server needs internet access to `api.telegram.org`. A bot set up before this update is imported automatically as “Bot Utama”, so the old setup keeps working.

## Email notifications
One SMTP sender account for the whole app; each camera has its own recipients.

1. **Settings** → **Email Notifications (SMTP Sender)** → fill in:
   - **SMTP host / port** — e.g. Gmail: `smtp.gmail.com` / `587` with STARTTLS, or `465` with SSL. Outlook: `smtp.office365.com` / `587`.
   - **SMTP username / password** — for Gmail, use an **App Password** (Google Account → Security → 2-Step Verification → App passwords), not your normal Gmail password.
   - **Sender email (From)** — the address notifications come from; leave empty to use the SMTP username.
2. Click **Save email settings**, then **Send test email** (enter a test recipient, or leave it empty to send to the sender address).
3. Open **Cameras** → **Edit** a camera → tick **Send email notifications** and enter the **recipients** (comma separated, e.g. `security@company.com, manager@company.com`).

Email notifications include the detection photo as an attachment. Telegram and email can both be on for the same camera; if one channel fails, the other still sends.

## Network siren alarms (Alarm PoE controller)
The app works with the WT32-ETH01 "Alarm PoE" firmware (`/status`, `/pulse`, `/off`, `/beep` with an `X-Token` token).
1. Upload the firmware with a **static IP** in the same network as the server, and a strong **TOKEN** (not `T001`).
2. In the app: **Alarms → + Add Alarm** → name, device IP (e.g. `10.8.137.99`), token, ring duration (seconds).
3. Click **Test Connection**: it checks the device is reachable and the token is right (the small buzzer beeps once; the siren stays quiet). Then **Save**.
4. **Cameras → Edit** → tick the alarms under *Ring these alarms when a person is detected* → **Save**. (The first alarm you add is linked to all cameras automatically.)
5. **Test 3s** on the Alarms page rings the siren for 3 seconds. **Stop all sirens** (Alarms page or Live page) silences every siren.

How it behaves:
- On each person event the app calls `/pulse?ms=<duration>`; the device turns itself off after that time, so the siren never rings forever even if the server or network goes down.
- *Time between alerts* on the camera also applies to the siren. For continuous ringing while someone stays in view, set the ring duration ≥ the time between alerts.
- The app checks every alarm every 15 seconds (Online / Offline / Ringing). If an alarm does not respond when it should ring, a Telegram warning is sent (at most once per 10 minutes per alarm).

## Start automatically when the server restarts
**macOS:** see step 7 of "Installation on macOS".

**Windows:** right-click **`3_autostart_windows.bat`** → **Run as administrator**.
The app runs in the background every time Windows starts, and port 8000 is opened in the firewall.
Access it from other PCs on the same network: `http://SERVER-IP:8000`.

> Note: in autostart mode the app runs as a system service, so a **laptop webcam usually cannot be used**. CCTV/RTSP cameras work normally. For webcam tests, use `2_start.bat`.

## HTTPS (encrypted connection on the local network)
1. Open `config.json` in Notepad (Windows) or TextEdit (Mac) and add `"https": true` (mind the comma on the previous line):
   ```json
   {
     "host": "0.0.0.0",
     "port": 8000,
     "username": "admin",
     "password": "admin123",
     "https": true
   }
   ```
2. Restart the app. A self-signed certificate is created automatically in `data/certs/`.
3. Open `https://localhost:8000` or `https://SERVER-IP:8000` (note: **https**, plain http no longer works).
4. The browser shows a "Your connection is not private" warning the first time → click **Advanced → Proceed**. This is normal for a self-signed certificate; the connection is still encrypted.

If the server's IP address changes, delete the `data/certs` folder and restart the app to create a new certificate.
To use your own certificate instead, add `"ssl_cert": "C:\\path\\server.crt"` and `"ssl_key": "C:\\path\\server.key"` to `config.json`.

## Data locations
- `data/app.db`: camera, event, and settings database
- `data/snapshots/`: event photos, one folder per date
- `data/server.log`: log when running via autostart
- `data/certs/`: HTTPS certificate (when HTTPS is enabled)
- `config.json`: port, login username and password

## Troubleshooting
| Problem | Solution |
|---|---|
| Browser shows "can't be reached" | Wait for "SERVER READY" in the black window, then refresh |
| "Cannot open the video source" | Check IP, username/password, port 554, special characters in the password; try the URL in VLC |
| Live view shows "loading AI model…" or "AI failed to load" | Install the Visual C++ Redistributable (link above) and restart the app |
| Webcam does not open | Close other apps using the camera (Zoom, Teams). Windows: Settings → Privacy → Camera. Mac: System Settings → Privacy & Security → Camera → allow Terminal |
| Mac: "cannot be opened because it is from an unidentified developer" | Right-click the .command file → Open → Open, or System Settings → Privacy & Security → Open Anyway |
| Mac: other devices cannot open the dashboard | System Settings → Network → Firewall: allow incoming connections for Python, or turn the firewall off on a trusted network |
| Choppy live view | Use the substream, or choose the "Fast" model |
| Cannot access from other PCs | Run `3_autostart_windows.bat` as administrator (opens the firewall); find the server IP with `ipconfig` |
| Alarm shows Offline | Ping the device IP from the server; check LAN/PoE cable, static IP, gateway and subnet in the firmware match the client's network |
| Alarm test says "Wrong token" | The token in the app must equal `TOKEN` in the .ino exactly (case-sensitive) |
| Telegram not sending | The server needs internet; check token/Chat ID; make sure you have messaged the bot. If a camera has specific bots ticked, only those bots send — check they are enabled in Settings |
| Email not sending | Check SMTP host/port and that STARTTLS (587) vs SSL (465) matches the port; for Gmail use an App Password, not the normal password; click **Send test email** and read the error message |
| Crowded camera never notifies / siren never rings | The count in Live View must reach the threshold at the same time; lower the threshold to test, or untick crowded mode. Note the notification interval (cooldown) still applies between alerts |
