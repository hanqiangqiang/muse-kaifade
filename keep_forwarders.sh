#!/usr/bin/env bash
# Keep both ADB forwarders alive; restart any that died.
# Run every minute via cron (douyin-fudai-forwarder-keeper).
# The 30s watchdogs also restart forwarders, but their wake is throttled to
# once per 10 min; this keeper closes that gap so a dead forwarder is back
# within ~1 minute. It only restarts the local forwarder process; it cannot
# fix the phone side (Tailscale / wireless debugging).
set -u

FORWARDER="$HOME/workspace/douyin-fudai/adb_tailscale_forward.py"

# pgrep patterns use a bracket trick so the pattern never literally matches
# this script's own command line.
ensure() {
  local ip="$1" local_port="$2" log="$3" pat="$4"
  if pgrep -f "$pat" >/dev/null 2>&1; then
    return 0
  fi
  (nohup python3 "$FORWARDER" "$ip" 5555 "$local_port" > "$log" 2>&1 &)
}

ensure "100.79.66.116" 15560 "/tmp/forward-k100-keeper.log" "adb_tailscale_forward.py 100.79.66.11[6]"
ensure "100.109.174.37" 15559 "/tmp/forward-huawei-keeper.log" "adb_tailscale_forward.py 100.109.174.3[7]"

# 2026-12-13: also keep the Windows channel keeper alive (15561/15564/15565
# second-level reconnect). It does not touch 15559/15560 above.
if ! pgrep -f "channel_keeper[.]sh" >/dev/null 2>&1; then
  (nohup bash "$HOME/workspace/douyin-fudai/channel_keeper.sh" >/tmp/channel-keeper.out 2>&1 &)
fi
