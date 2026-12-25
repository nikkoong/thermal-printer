#!/bin/bash
# Checks the installed app on a Mac without a printer. Used by CI.
set -euo pipefail
api=http://127.0.0.1:8787/api
log="$HOME/Library/Logs/Thermal.log"
trap 'code=$?; [ $code -eq 0 ] || { echo "--- log"; tail -40 "$log"; ls ~/Library/Logs/DiagnosticReports 2>/dev/null | tail; }' EXIT

wait_for() { for _ in $(seq 60); do "$@" >/dev/null 2>&1 && return; sleep 0.5; done; echo "Timed out: $*"; return 1; }
running() { pgrep -f "Thermal/venv/bin/thermal serve"; }

echo "1. The app starts the service, and its window loads the page"
wait_for curl -fs $api/health
wait_for grep -q "GET /api/queue" "$log"  # The last thing the page asks for while opening.
sleep 3
screencapture -x /tmp/thermal-window.png || true

echo "2. Bluetooth problems are explained, and do not crash the service"
service=$(running)
curl -s --max-time 30 "$api/devices?timeout=2"; echo
[ "$(running)" = "$service" ]

echo "3. A print waits when there is no printer, and can be cancelled"
id=$(curl -fs $api/queue -H 'Content-Type: application/json' -d '{"message":"hi"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
sleep 3
curl -fs $api/queue; echo
curl -fs -X DELETE "$api/queue/$id"; echo

echo "4. Files opened with Thermal are printed"
curl -fs $api/connect -H 'Content-Type: application/json' -d '{"transport":"mock","persist":false}' >/dev/null
echo "From a file" > /tmp/note.txt
open -b io.github.nikkoong.thermal /tmp/note.txt
done_printing() { curl -fs $api/queue | grep -q '"state":"done"'; }
wait_for done_printing

echo "5. The service comes back after a crash"
kill -9 "$(running)"
sleep 1
wait_for curl -fs $api/health

echo "6. Quitting ends the app and the service"
osascript -e 'tell application id "io.github.nikkoong.thermal" to quit'
gone() { ! running && ! pgrep -f Thermal.app/Contents/MacOS/Thermal; }
wait_for gone
echo "All good"
