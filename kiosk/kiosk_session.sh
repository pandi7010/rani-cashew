#!/bin/bash
# "GSN Kiosk" X session: no desktop, no window manager, no panel, no Alt+Tab: only the grader (started by the login screen, see gsn-kiosk.desktop).
# EXIT (password) ends the program with code 0 -> the session ends -> login screen. SHUTDOWN powers the computer off.
# A crash (exit code not 0) restarts the grader after 3 s; 5 crashes within 60 s end the session (so it can never loop for ever).
# GSN_KIOSK_APP: another program to run (tests only).
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="$DIR/logs/kiosk_session.log"
APP="${GSN_KIOSK_APP:-cashew_cnn_grader.py}"
cd "$DIR" || exit 1
mkdir -p "$DIR/logs"
export GSN_KIOSK_SESSION=1
xset s off -dpms s noblank 2>/dev/null          # no screen saver, no blanking
xsetroot -solid black 2>/dev/null
echo "$(date '+%F %T') kiosk session: start ($APP)" >> "$LOG"
sleep "${GSN_KIOSK_WAIT:-15}"                      # camera and network come up (same wait as the normal autostart)
crashes=()
while true; do
    python3 "$APP" >> "$LOG" 2>&1
    code=$?
    echo "$(date '+%F %T') kiosk session: program ended with code $code" >> "$LOG"
    [ "$code" -eq 0 ] && break
    now=$(date +%s); crashes+=("$now")
    recent=(); for t in "${crashes[@]}"; do [ $((now - t)) -le 60 ] && recent+=("$t"); done; crashes=("${recent[@]}")
    if [ "${#crashes[@]}" -ge 5 ]; then echo "$(date '+%F %T') kiosk session: 5 crashes within 60 s, ending the session" >> "$LOG"; break; fi
    sleep 3
done
echo "$(date '+%F %T') kiosk session: end" >> "$LOG"
