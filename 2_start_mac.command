#!/bin/bash
# Start - CCTV Person Detection (macOS). Keep this window open while the app runs.
cd "$(dirname "$0")" || exit 1
if [ ! -x venv/bin/python ]; then
  echo "Not installed yet. Run 1_install_mac.command first."
  read -r -p "Press Enter to close..."; exit 1
fi
venv/bin/python -c "import cryptography" >/dev/null 2>&1 || venv/bin/python -m pip install -q -r requirements.txt
echo "=========================================="
echo "  CCTV Person Detection"
echo "  Loading... wait for \"SERVER READY\" (10-30 seconds)"
echo "  The browser opens automatically (http or https://localhost:8000)"
echo "  Default login: admin / admin123  (change it in config.json)"
echo "  Close this window (or press Ctrl+C) to stop the app."
echo "=========================================="
OPEN_BROWSER=1 venv/bin/python -m app.main
echo
echo "*** The server has stopped. If there is an error above, take a screenshot and send it. ***"
read -r -p "Press Enter to close..."
