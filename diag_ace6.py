#!/usr/bin/env python3
"""Ace 6 screenshot / UIAutomator diagnostics (read-only on the phone).

No taps, no app launches, no fudai interaction. Writes raw evidence to
~/workspace/douyin-fudai/diag-ace6-2026-12-08/ (local only, never pushed).
All timings in seconds, measured with time.monotonic() around the adb call.
"""
import io
import json
import subprocess
import sys
import time
from pathlib import Path

ADB = "/home/hatch/workspace/android-emulator/sdk/platform-tools/adb"
SERIAL = "127.0.0.1:15555"
OUT = Path("/home/hatch/workspace/douyin-fudai/diag-ace6-2026-12-08")
OUT.mkdir(parents=True, exist_ok=True)
LOG = OUT / "diag-log.jsonl"

results = []


def log(rec):
    rec["t"] = time.strftime("%H:%M:%S")
    results.append(rec)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False), flush=True)


def run(args, timeout=60.0):
    t0 = time.monotonic()
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
        dt = time.monotonic() - t0
        return p, dt, None
    except subprocess.TimeoutExpired:
        return None, time.monotonic() - t0, "TIMEOUT"


def adb(*args, timeout=60.0):
    return run([ADB, "-s", SERIAL, *args], timeout=timeout)


def png_info(data: bytes):
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        return {"bytes": len(data), "resolution": f"{img.width}x{img.height}"}
    except Exception as exc:
        return {"bytes": len(data), "resolution": f"ERR {exc}"}


def devices_check(n=5):
    for i in range(n):
        p, dt, err = adb("devices", timeout=15)
        log({"case": "adb-devices", "i": i + 1, "seconds": round(dt, 3),
             "ok": bool(p and p.returncode == 0 and b"device" in p.stdout),
             "err": err})


def exec_out_shots(n=5, tag="override"):
    for i in range(n):
        p, dt, err = adb("exec-out", "screencap", "-p", timeout=60)
        info = png_info(p.stdout) if p else {"bytes": 0, "resolution": "none"}
        ok = bool(p and p.returncode == 0 and p.stdout.startswith(b"\x89PNG"))
        (OUT / f"{tag}-execout-{i+1}.png").write_bytes(p.stdout if p else b"")
        log({"case": "exec-out-screencap", "tag": tag, "i": i + 1,
             "seconds": round(dt, 3), "ok": ok, **info, "err": err})


def shell_plus_pull(n=5, tag="override"):
    for i in range(n):
        p1, dt1, err1 = adb("shell", "screencap", "-p", "/sdcard/diag-shot.png",
                           timeout=60)
        gen_ok = bool(p1 and p1.returncode == 0)
        p2, dt2, err2 = adb("pull", "/sdcard/diag-shot.png",
                            str(OUT / f"{tag}-shellpull-{i+1}.png"), timeout=120)
        data = (OUT / f"{tag}-shellpull-{i+1}.png").read_bytes() \
            if (OUT / f"{tag}-shellpull-{i+1}.png").exists() else b""
        info = png_info(data) if data else {"bytes": 0, "resolution": "none"}
        adb("shell", "rm", "/sdcard/diag-shot.png", timeout=15)
        log({"case": "shell-screencap-to-file+pull", "tag": tag, "i": i + 1,
             "gen_seconds": round(dt1, 3), "pull_seconds": round(dt2, 3),
             "total_seconds": round(dt1 + dt2, 3),
             "gen_ok": gen_ok, "pull_ok": bool(p2 and p2.returncode == 0),
             **info, "err": err1 or err2})


def ui_dump(n=3, compressed=False, tag="live-room"):
    args = ["shell", "uiautomator", "dump"]
    if compressed:
        args.append("--compressed")
    args.append("/sdcard/window_dump.xml")
    for i in range(n):
        p, dt, err = adb(*args, timeout=35)
        out = (p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")) if p else ""
        ok = "dumped to" in out
        size = None
        if ok:
            p2, _, _ = adb("shell", "stat", "-c", "%s", "/sdcard/window_dump.xml",
                           timeout=15)
            size = p2.stdout.decode().strip() if p2 else None
        log({"case": "uiautomator-dump", "tag": tag, "i": i + 1,
             "compressed": compressed, "seconds": round(dt, 3), "ok": ok,
             "xml_bytes": size, "err": err or None,
             "output": out.strip()[:300]})


def wm_state():
    p, _, _ = adb("shell", "wm", "size", timeout=15)
    q, _, _ = adb("shell", "wm", "density", timeout=15)
    s = (p.stdout.decode() if p else "") + (q.stdout.decode() if q else "")
    log({"case": "wm-state", "raw": s.strip().replace("\n", " | ")})
    return s


def current_activity():
    p, _, _ = adb("shell", "dumpsys", "activity", "activities", timeout=20)
    txt = p.stdout.decode(errors="replace") if p else ""
    for line in txt.splitlines():
        if "ResumedActivity" in line or "mFocusedApp" in line:
            log({"case": "activity", "raw": line.strip()[:200]})
            return
    log({"case": "activity", "raw": "not-found"})


if __name__ == "__main__":
    phase = sys.argv[1] if len(sys.argv) > 1 else "live-override"
    if phase == "live-override":
        wm_state()
        current_activity()
        devices_check(5)
        exec_out_shots(5, "override")
        shell_plus_pull(5, "override")
        ui_dump(3, False, "live-room")
        ui_dump(3, True, "live-room")
    elif phase == "live-retest":
        current_activity()
        ui_dump(3, False, "live-room-retest")
        ui_dump(3, True, "live-room-retest")
    elif phase == "native":
        wm_state()
        current_activity()
        exec_out_shots(5, "native")
        shell_plus_pull(5, "native")
        ui_dump(3, False, "live-room-native")
    elif phase == "static":
        wm_state()
        current_activity()
        ui_dump(3, False, "static-home")
        ui_dump(3, True, "static-home")
        ui_dump(3, False, "static-settings")
    print("DONE", phase, flush=True)
