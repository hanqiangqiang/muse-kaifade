#!/usr/bin/env bash
# Channel keeper (2026-12-13): second-level auto-reconnect for the three
# Windows channels. Does NOT touch 15559/15560 (owned by
# douyin-fudai-forwarder-keeper via keep_forwarders.sh).
#   15561 -> Windows adb service 100.72.116.52:5038 (python forwarder)
#   15564 -> Windows SSH        100.72.116.52:22   (python forwarder)
#   15565 -> OCR bridge 127.0.0.1:8765 via ssh -L with ServerAlive heartbeat
# Loop: every 5s ensure processes; every 30s curl /health; if tunnel is
# listening but health fails 3x in a row, restart the ssh tunnel only.
set -u
DIR="$HOME/workspace/douyin-fudai"
LOG="/tmp/channel-keeper.log"
TOKEN_FILE="$DIR/windows-bridge/.token"
fail=0; tick=0
log(){ echo "$(date '+%F %T') $*" >> "$LOG"; }
ensure_fwd(){ # port target_port pattern
  if ! pgrep -f "$3" >/dev/null 2>&1; then
    (nohup python3 "$DIR/adb_tailscale_forward.py" 100.72.116.52 "$2" "$1" >>"/tmp/fwd-$1.log" 2>&1 &)
    log "restarted forwarder $1 -> 100.72.116.52:$2"
  fi
}
ensure_tunnel(){
  if ! pgrep -f "ssh .*15564.*-L 15565" >/dev/null 2>&1; then
    (nohup ssh -i /home/hatch/.ssh/id_ed25519 -p 15564 -N -L 15565:127.0.0.1:8765 \
      -o StrictHostKeyChecking=accept-new -o ExitOnForwardFailure=yes \
      -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
      18501@127.0.0.1 >>/tmp/ocr-tunnel.log 2>&1 &)
    log "restarted ssh tunnel 15565 (ServerAlive 15x3)"
  fi
}
log "channel_keeper started pid=$$"
while true; do
  ensure_fwd 15561 5038 "adb_tailscale_forward.py 100.72.116.52 5038 1556[1]"
  ensure_fwd 15564 22   "adb_tailscale_forward.py 100.72.116.52 22 1556[4]"
  ensure_tunnel
  tick=$((tick+1))
  if [ $((tick % 6)) -eq 0 ]; then
    if curl -s -m 8 -H "X-Token: $(cat "$TOKEN_FILE")" http://127.0.0.1:15565/health 2>/dev/null | grep -q '"ok": true'; then
      [ "$fail" -gt 0 ] && log "health recovered after $fail failures"
      fail=0
    else
      fail=$((fail+1)); log "health fail #$fail"
      if [ "$fail" -ge 3 ]; then
        # tunnel process alive but dead inside: kill only our tunnel pattern
        pkill -f "ssh -i /home/hatch/.ssh/id_ed25519 -p 15564 -N -L 15565" 2>/dev/null
        log "killed stale ssh tunnel after 3 health fails; will restart next tick"
        fail=0
      fi
    fi
  fi
  sleep 5
done
