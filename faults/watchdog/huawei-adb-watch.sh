#!/usr/bin/env bash
# Watchdog for the Huawei Mate 20 Pro ADB link (Douyin lucky-bag drawing).
# Polls: can we still reach the phone through the local Tailscale forwarder?
# Silent when healthy; wakes the worker (throttled to once per 10 min) when down.
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

ADB=/home/hatch/workspace/android-emulator/sdk/platform-tools/adb
STATE_DIR="$HOME/hooks/state"
STATE_FILE="$STATE_DIR/huawei-adb-watch.last-wake"

if timeout 10 "$ADB" -s 127.0.0.1:15559 shell echo ok 2>/dev/null | grep -q '^ok$'; then
  silent "huawei adb ok"
  exit 0
fi

# Down: throttle wakes to at most once per 10 minutes.
now=$(date +%s)
if [ -f "$STATE_FILE" ]; then
  last=$(cat "$STATE_FILE" 2>/dev/null || echo 0)
  if [ $((now - last)) -lt 600 ]; then
    silent "huawei adb down, wake throttled"
    exit 0
  fi
fi

if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  silent "dry run: huawei adb down (would wake)"
  exit 0
fi

mkdir -p "$STATE_DIR"
echo "$now" > "$STATE_FILE"
wake "huawei adb unreachable" '{"device":"127.0.0.1:15559","phone":"100.109.174.37","goal":"douyin-lucky-bag-drawing"}'
