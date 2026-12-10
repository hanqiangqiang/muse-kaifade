#!/usr/bin/env bash
# Watchdog for the Redmi K100 ADB link (Douyin lucky-bag drawing).
# Polls: can we still reach the phone through the local Tailscale forwarder?
# Silent when healthy; wakes the worker (throttled to once per 10 min) when down.
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

ADB=/home/hatch/workspace/android-emulator/sdk/platform-tools/adb
STATE_DIR="$HOME/hooks/state"
STATE_FILE="$STATE_DIR/redmi-adb-watch.last-wake"

if timeout 10 "$ADB" -s 127.0.0.1:15560 shell echo ok 2>/dev/null | grep -q '^ok$'; then
  silent "redmi adb ok"
  exit 0
fi

# Down: throttle wakes to at most once per 10 minutes.
now=$(date +%s)
if [ -f "$STATE_FILE" ]; then
  last=$(cat "$STATE_FILE" 2>/dev/null || echo 0)
  if [ $((now - last)) -lt 600 ]; then
    silent "redmi adb down, wake throttled"
    exit 0
  fi
fi

if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  silent "dry run: redmi adb down (would wake)"
  exit 0
fi

mkdir -p "$STATE_DIR"
echo "$now" > "$STATE_FILE"
wake "redmi adb unreachable" '{"device":"127.0.0.1:15560","phone":"100.79.66.116","goal":"douyin-lucky-bag-drawing"}'
