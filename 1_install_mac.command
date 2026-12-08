#!/bin/bash
# Install - CCTV Person Detection (macOS)
cd "$(dirname "$0")" || exit 1
echo "=========================================="
echo "  INSTALL - CCTV Person Detection (macOS)"
echo "=========================================="
echo

PY=""
for v in 3.12 3.13 3.11 3.14 3.10; do
  if command -v "python$v" >/dev/null 2>&1; then PY="python$v"; break; fi
done
if [ -z "$PY" ] && command -v python3 >/dev/null 2>&1; then PY="python3"; fi
if [ -z "$PY" ]; then
  echo "Python is not installed."
  echo "Download Python 3.12 from https://www.python.org/downloads/macos/"
  echo "Then run this file again."
  read -r -p "Press Enter to close..."; exit 1
fi
if ! "$PY" -c "import sys; exit(0 if (3,10) <= sys.version_info[:2] <= (3,14) else 1)"; then
  echo "Unsupported Python version: $("$PY" --version). Python 3.10 - 3.14 is required."
  echo "Download Python 3.12 from https://www.python.org/downloads/macos/"
  read -r -p "Press Enter to close..."; exit 1
fi
echo "Using $("$PY" --version)"
echo

set -e
echo "[1/4] Creating virtual environment..."
[ -d venv ] || "$PY" -m venv venv
echo "[2/4] Updating pip..."
venv/bin/python -m pip install --upgrade pip
echo "[3/4] Installing libraries (AI, web server). This can take 5-15 minutes..."
venv/bin/python -m pip install -r requirements.txt
echo "[4/4] Preparing the person detection AI models..."
mkdir -p models
(cd models && ../venv/bin/python -c "from ultralytics import YOLO; [YOLO(m) for m in ('yolo26n.pt','yolo26s.pt')]; print('Models ready')")
chmod +x ./*.command
echo
echo "=========================================="
echo "  INSTALL COMPLETE"
echo "  Double-click 2_start_mac.command to launch the app."
echo "=========================================="
read -r -p "Press Enter to close..."
