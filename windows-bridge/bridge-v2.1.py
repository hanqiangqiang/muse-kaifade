#!/usr/bin/env python3
"""Windows local bridge v2.1: adb screenshot + RapidOCR (reliability fixes).

Same interface / coordinate system (720x1560) / X-Token auth as v2.
Changes vs v2:
  - all adb operations serialized with a device lock (try/finally)
  - tighter, configurable timeouts: probe 5s, tap/swipe/key 8s,
    screenshot 15s, shell 15s (env BRIDGE_TIMEOUT_*)
  - tap/swipe/key/shell check returncode; failure is reported, never
    faked as success; adb timeout returns 504 quickly
  - region/scale/coordinate/required-field validation -> HTTP 400
  - OCR model warmed up at startup (no ~22s first-request stall)
  - JSONL structured log: time, endpoint, ms, status, error (no token,
    no shell command text)
  - daemon_threads on the HTTP server

Endpoints (header X-Token required):
  GET  /health          -> {"ok": true, "device": "..."}
  GET  /ocr[?region=x,y,w,h&scale=1] -> {"shot_ms","ocr_ms","lines":[...]}
  GET  /shot            -> PNG screenshot
  POST /tap   {"x":..,"y":..}
  POST /swipe {"x1":..,"y1":..,"x2":..,"y2":..,"ms":300}
  POST /key   {"code":4}
  POST /shell {"cmd":"..."}

Config via environment: BRIDGE_TOKEN (required), BRIDGE_PORT (8765),
ADB_SERIAL (192.168.31.219:5555), BRIDGE_BIND (127.0.0.1),
BRIDGE_LOG (bridge.jsonl next to this file),
BRIDGE_TIMEOUT_PROBE/_ACTION/_SHOT/_SHELL (seconds).
"""
import io
import json
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BRIDGE_TOKEN", "")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
BIND = os.environ.get("BRIDGE_BIND", "127.0.0.1")
SERIAL = os.environ.get("ADB_SERIAL", "192.168.31.219:5555")
LOG_PATH = os.environ.get(
    "BRIDGE_LOG",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.jsonl"),
)

SCREEN_W, SCREEN_H = 720, 1560


def _timeout(name, default):
    try:
        v = float(os.environ.get(name, default))
        return v if 0 < v <= 60 else float(default)
    except (TypeError, ValueError):
        return float(default)


TIMEOUT_PROBE = _timeout("BRIDGE_TIMEOUT_PROBE", 5)
TIMEOUT_ACTION = _timeout("BRIDGE_TIMEOUT_ACTION", 8)
TIMEOUT_SHOT = _timeout("BRIDGE_TIMEOUT_SHOT", 15)
TIMEOUT_SHELL = _timeout("BRIDGE_TIMEOUT_SHELL", 15)

_ocr = None
_ocr_lock = threading.Lock()
_device_lock = threading.Lock()
_log_lock = threading.Lock()


class BadRequest(ValueError):
    pass


class AdbError(RuntimeError):
    def __init__(self, msg, rc=None):
        super().__init__(msg)
        self.rc = rc


class AdbTimeout(AdbError):
    pass


def log_event(endpoint, ms, status, error=None):
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "endpoint": endpoint,
        "ms": int(ms),
        "status": status,
    }
    if error:
        rec["error"] = str(error)[:300]
    try:
        with _log_lock:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass  # logging must never break the bridge


def get_ocr():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr = RapidOCR()
    return _ocr


def warmup_ocr():
    """Load the OCR model (and run one tiny inference) at startup."""
    t0 = time.time()
    ocr = get_ocr()
    try:
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (64, 32), "white").save(buf, format="PNG")
        with _ocr_lock:
            ocr(buf.getvalue())
    except Exception:  # noqa: BLE001 - model load alone still helps
        pass
    log_event("warmup", (time.time() - t0) * 1000, 200)
    return True


def adb(*args, timeout=TIMEOUT_ACTION):
    """Run one adb command, serialized; raise on timeout/nonzero rc."""
    with _device_lock:
        try:
            r = subprocess.run(
                ["adb", "-s", SERIAL, *args],
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise AdbTimeout(f"adb timeout after {timeout}s: {args[:2]}")
    if r.returncode != 0:
        raise AdbError(
            f"adb failed rc={r.returncode}: {r.stderr[:200]!r}", rc=r.returncode
        )
    return r


def screenshot_png():
    r = adb("exec-out", "screencap", "-p", timeout=TIMEOUT_SHOT)
    if not r.stdout.startswith(b"\x89PNG"):
        raise AdbError(f"screencap not PNG ({len(r.stdout)} bytes)")
    return r.stdout


# ---------- validation ----------
def _int_field(data, name, lo, hi):
    if name not in data:
        raise BadRequest(f"missing field: {name}")
    v = data[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
        raise BadRequest(f"field {name} must be an integer")
    v = int(v)
    if not lo <= v <= hi:
        raise BadRequest(f"field {name}={v} out of range {lo}-{hi}")
    return v


def validate_tap(data):
    return (
        _int_field(data, "x", 0, SCREEN_W - 1),
        _int_field(data, "y", 0, SCREEN_H - 1),
    )


def validate_swipe(data):
    return (
        _int_field(data, "x1", 0, SCREEN_W - 1),
        _int_field(data, "y1", 0, SCREEN_H - 1),
        _int_field(data, "x2", 0, SCREEN_W - 1),
        _int_field(data, "y2", 0, SCREEN_H - 1),
        _int_field(data, "ms", 0, 5000) if "ms" in data else 300,
    )


def validate_key(data):
    return _int_field(data, "code", 0, 300)


def validate_shell(data):
    cmd = data.get("cmd")
    if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 500:
        raise BadRequest("field cmd must be a non-empty string <=500 chars")
    return cmd


def parse_ocr_params(query):
    q = parse_qs(query)
    region = q.get("region", [None])[0]
    try:
        scale = float(q.get("scale", ["1"])[0])
    except ValueError:
        raise BadRequest("scale must be a number")
    if not 0.1 <= scale <= 2.0:
        raise BadRequest("scale out of range 0.1-2.0")
    parsed_region = None
    if region is not None:
        parts = region.split(",")
        if len(parts) != 4:
            raise BadRequest("region must be x,y,w,h")
        try:
            ox, oy, w, h = (int(p) for p in parts)
        except ValueError:
            raise BadRequest("region must be integers x,y,w,h")
        if ox < 0 or oy < 0 or w <= 0 or h <= 0:
            raise BadRequest("region x,y>=0 and w,h>0 required")
        if ox + w > SCREEN_W or oy + h > SCREEN_H:
            raise BadRequest(
                f"region {region} exceeds screen {SCREEN_W}x{SCREEN_H}"
            )
        parsed_region = (ox, oy, w, h)
    return parsed_region, scale


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quiet
        pass

    def _auth(self):
        return bool(TOKEN) and self.headers.get("X-Token") == TOKEN

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return code

    def _handle(self, fn):
        t0 = time.time()
        endpoint = urlparse(self.path).path
        status, error = 500, None
        try:
            if not self._auth():
                status = self._json({"error": "unauthorized"}, 401)
                return
            status = fn()
        except BadRequest as e:
            error = str(e)
            status = self._json({"error": error}, 400)
        except AdbTimeout as e:
            error = str(e)
            status = self._json({"error": error, "timeout": True}, 504)
        except AdbError as e:
            error = str(e)
            status = self._json({"error": error, "rc": e.rc}, 502)
        except Exception as e:  # noqa: BLE001
            error = str(e)
            status = self._json({"error": error}, 500)
        finally:
            log_event(endpoint, (time.time() - t0) * 1000, status, error)

    def do_GET(self):
        def fn():
            path = urlparse(self.path).path
            if path == "/health":
                try:
                    r = adb("shell", "echo", "ok", timeout=TIMEOUT_PROBE)
                    ok = r.stdout.strip() == b"ok"
                except AdbError:
                    ok = False
                return self._json({"ok": ok, "device": SERIAL})
            if path == "/shot":
                png = screenshot_png()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
                return 200
            if path == "/ocr":
                region, scale = parse_ocr_params(urlparse(self.path).query)
                t0 = time.time()
                png = screenshot_png()
                t1 = time.time()
                ox = oy = 0
                img = png
                if region or scale != 1:
                    from PIL import Image

                    im = Image.open(io.BytesIO(png))
                    if region:
                        ox, oy, w, h = region
                        im = im.crop((ox, oy, ox + w, oy + h))
                    if scale != 1:
                        im = im.resize(
                            (
                                max(1, int(im.width * scale)),
                                max(1, int(im.height * scale)),
                            )
                        )
                    buf = io.BytesIO()
                    im.save(buf, format="PNG")
                    img = buf.getvalue()
                with _ocr_lock:
                    result, _ = get_ocr()(img)
                lines = []
                for box, text, score in result or []:
                    xs = [p[0] for p in box]
                    ys = [p[1] for p in box]
                    lines.append(
                        {
                            "text": text,
                            "score": round(float(score), 3),
                            "x": int(sum(xs) / 4 / scale) + ox,
                            "y": int(sum(ys) / 4 / scale) + oy,
                        }
                    )
                return self._json(
                    {
                        "shot_ms": int((t1 - t0) * 1000),
                        "ocr_ms": int((time.time() - t1) * 1000),
                        "lines": lines,
                    }
                )
            return self._json({"error": "not found"}, 404)

        self._handle(fn)

    def do_POST(self):
        def fn():
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 65536:
                raise BadRequest("invalid Content-Length")
            try:
                data = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                raise BadRequest("body must be JSON")
            if not isinstance(data, dict):
                raise BadRequest("body must be a JSON object")
            path = urlparse(self.path).path
            if path == "/tap":
                x, y = validate_tap(data)
                adb("shell", "input", "tap", str(x), str(y),
                    timeout=TIMEOUT_ACTION)
            elif path == "/swipe":
                x1, y1, x2, y2, ms = validate_swipe(data)
                adb("shell", "input", "swipe", str(x1), str(y1),
                    str(x2), str(y2), str(ms), timeout=TIMEOUT_ACTION)
            elif path == "/key":
                code = validate_key(data)
                adb("shell", "input", "keyevent", str(code),
                    timeout=TIMEOUT_ACTION)
            elif path == "/shell":
                cmd = validate_shell(data)
                r = adb("shell", cmd, timeout=TIMEOUT_SHELL)
                return self._json(
                    {"out": r.stdout.decode(errors="replace")[:2000]}
                )
            else:
                return self._json({"error": "not found"}, 404)
            return self._json({"ok": True})

        self._handle(fn)


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("set BRIDGE_TOKEN first")
    print(f"bridge v2.1 on {BIND}:{PORT}, device {SERIAL}, warming OCR...")
    warmup_ocr()
    print("OCR warm, serving")
    BridgeServer((BIND, PORT), Handler).serve_forever()
