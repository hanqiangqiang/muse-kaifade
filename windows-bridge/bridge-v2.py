#!/usr/bin/env python3
"""Windows local bridge: adb screenshot + RapidOCR on the Windows PC.

Runs on the user's Windows machine (same LAN as the phone).
Muse reaches it over Tailscale; only text results travel back,
screenshots stay on Windows unless explicitly requested.

Endpoints (header X-Token required):
  GET  /health          -> {"ok": true, "device": "..."}
  GET  /ocr             -> screenshot + OCR: {"ms":..., "lines":[{text,score,box}]}
  GET  /shot            -> PNG screenshot (for key confirmations)
  POST /tap   {"x":..,"y":..}
  POST /swipe {"x1":..,"y1":..,"x2":..,"y2":..,"ms":300}
  POST /key   {"code":4}
  POST /shell {"cmd":"..."}   (adb shell, for probe/recovery)

Config via environment: BRIDGE_TOKEN (required), BRIDGE_PORT (8765),
ADB_SERIAL (192.168.31.219:5555), BRIDGE_BIND (Tailscale IP).
"""
import json
import os
import subprocess
import threading
import time
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BRIDGE_TOKEN", "")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
BIND = os.environ.get("BRIDGE_BIND", "100.72.116.52")
SERIAL = os.environ.get("ADB_SERIAL", "192.168.31.219:5555")

_ocr = None
_ocr_lock = threading.Lock()


def get_ocr():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr = RapidOCR()
    return _ocr


def adb(*args, timeout=30):
    return subprocess.run(
        ["adb", "-s", SERIAL, *args],
        capture_output=True,
        timeout=timeout,
    )


def screenshot_png():
    r = adb("exec-out", "screencap", "-p", timeout=30)
    if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
        raise RuntimeError(f"screencap failed rc={r.returncode} {r.stderr[:200]!r}")
    return r.stdout


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quiet
        pass

    def _auth(self):
        return TOKEN and self.headers.get("X-Token") == TOKEN

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        try:
            if self.path == "/health":
                r = adb("shell", "echo", "ok", timeout=10)
                return self._json(
                    {"ok": r.stdout.strip() == b"ok", "device": SERIAL}
                )
            if self.path == "/shot":
                png = screenshot_png()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
                return
            if self.path.startswith("/ocr"):
                q = parse_qs(urlparse(self.path).query)
                region = q.get("region", [None])[0]
                scale = float(q.get("scale", ["1"])[0])
                t0 = time.time()
                png = screenshot_png()
                t1 = time.time()
                ox = oy = 0
                img = png
                if region or scale != 1:
                    import io
                    from PIL import Image
                    im = Image.open(io.BytesIO(png))
                    if region:
                        ox, oy, w, h = [int(v) for v in region.split(",")]
                        im = im.crop((ox, oy, ox + w, oy + h))
                    if scale != 1:
                        im = im.resize((max(1,int(im.width*scale)), max(1,int(im.height*scale))))
                    buf = io.BytesIO(); im.save(buf, format="PNG"); img = buf.getvalue()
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
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)}, 500)

    def do_POST(self):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/tap":
                adb("shell", "input", "tap", str(data["x"]), str(data["y"]))
            elif self.path == "/swipe":
                adb(
                    "shell", "input", "swipe",
                    str(data["x1"]), str(data["y1"]),
                    str(data["x2"]), str(data["y2"]),
                    str(data.get("ms", 300)),
                )
            elif self.path == "/key":
                adb("shell", "input", "keyevent", str(data["code"]))
            elif self.path == "/shell":
                r = adb("shell", data["cmd"], timeout=30)
                return self._json(
                    {"out": r.stdout.decode(errors="replace")[:2000]}
                )
            else:
                return self._json({"error": "not found"}, 404)
            return self._json({"ok": True})
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)}, 500)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("set BRIDGE_TOKEN first")
    print(f"bridge on {BIND}:{PORT}, device {SERIAL}")
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
