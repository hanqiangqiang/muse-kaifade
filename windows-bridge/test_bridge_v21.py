#!/usr/bin/env python3
"""Local unit/mock tests for bridge-v2.1.py. No phone, no network service
beyond loopback test server with mocked adb."""
import importlib.util
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from unittest import mock

os.environ["BRIDGE_TOKEN"] = "test-token"
_tmp = tempfile.mkdtemp()
os.environ["BRIDGE_LOG"] = os.path.join(_tmp, "bridge.jsonl")

_spec = importlib.util.spec_from_file_location(
    "bridge_v21", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "bridge-v2.1.py"))
bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)


def fake_run_factory(rc=0, out=b"ok\n", delay=0, tracker=None):
    def fake_run(cmd, capture_output=True, timeout=None):
        if tracker is not None:
            with tracker["lock"]:
                tracker["active"] += 1
                tracker["max"] = max(tracker["max"], tracker["active"])
            time.sleep(delay)
            with tracker["lock"]:
                tracker["active"] -= 1
        return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr=b"err")
    return fake_run


class TestValidation(unittest.TestCase):
    def test_tap_ok_and_bounds(self):
        self.assertEqual(bridge.validate_tap({"x": 60, "y": 248}), (60, 248))
        for bad in ({"x": 720, "y": 0}, {"x": -1, "y": 0}, {"x": 1},
                    {"x": "a", "y": 1}, {"x": True, "y": 1}):
            with self.assertRaises(bridge.BadRequest):
                bridge.validate_tap(bad)

    def test_swipe_key_shell(self):
        self.assertEqual(
            bridge.validate_swipe({"x1": 0, "y1": 0, "x2": 10, "y2": 10}),
            (0, 0, 10, 10, 300))
        with self.assertRaises(bridge.BadRequest):
            bridge.validate_swipe({"x1": 0, "y1": 0, "x2": 10, "y2": 9999})
        self.assertEqual(bridge.validate_key({"code": 4}), 4)
        with self.assertRaises(bridge.BadRequest):
            bridge.validate_key({"code": 999})
        self.assertEqual(bridge.validate_shell({"cmd": "echo ok"}), "echo ok")
        for bad in ({}, {"cmd": ""}, {"cmd": 3}):
            with self.assertRaises(bridge.BadRequest):
                bridge.validate_shell(bad)

    def test_ocr_params(self):
        self.assertEqual(bridge.parse_ocr_params(""), (None, 1.0))
        self.assertEqual(bridge.parse_ocr_params("region=0,0,200,300&scale=0.5"),
                         ((0, 0, 200, 300), 0.5))
        for bad in ("region=700,0,100,100", "region=0,1500,10,100",
                    "region=1,2,3", "region=a,b,c,d", "scale=0",
                    "scale=9", "scale=x"):
            with self.assertRaises(bridge.BadRequest, msg=bad):
                bridge.parse_ocr_params(bad)


class TestAdb(unittest.TestCase):
    def test_returncode_nonzero_raises(self):
        with mock.patch.object(bridge.subprocess, "run",
                               fake_run_factory(rc=1)):
            with self.assertRaises(bridge.AdbError) as cm:
                bridge.adb("shell", "input", "tap", "1", "1")
            self.assertEqual(cm.exception.rc, 1)

    def test_timeout_raises_quickly(self):
        def boom(cmd, capture_output=True, timeout=None):
            raise subprocess.TimeoutExpired(cmd, timeout)
        with mock.patch.object(bridge.subprocess, "run", boom):
            t0 = time.time()
            with self.assertRaises(bridge.AdbTimeout):
                bridge.adb("shell", "echo", "ok", timeout=5)
            self.assertLess(time.time() - t0, 2)

    def test_concurrent_adb_serialized(self):
        tracker = {"lock": threading.Lock(), "active": 0, "max": 0}
        with mock.patch.object(bridge.subprocess, "run",
                               fake_run_factory(delay=0.05, tracker=tracker)):
            threads = [threading.Thread(
                target=lambda: bridge.adb("shell", "echo", "ok"))
                for _ in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(tracker["max"], 1)

    def test_timeouts_configured(self):
        self.assertEqual(bridge.TIMEOUT_PROBE, 5)
        self.assertEqual(bridge.TIMEOUT_ACTION, 8)
        self.assertTrue(12 <= bridge.TIMEOUT_SHOT <= 15)


class TestWarmupAndLog(unittest.TestCase):
    def test_warmup_calls_ocr(self):
        calls = []
        fake_ocr = lambda img: (calls.append(len(img)), (None, None))[1]
        with mock.patch.object(bridge, "get_ocr", return_value=fake_ocr):
            self.assertTrue(bridge.warmup_ocr())
        self.assertEqual(len(calls), 1)

    def test_log_jsonl_no_token(self):
        bridge.log_event("/tap", 12, 200)
        with open(os.environ["BRIDGE_LOG"], encoding="utf-8") as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertTrue(any(r["endpoint"] == "/tap" for r in lines))
        self.assertNotIn("test-token", json.dumps(lines))


class TestHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = bridge.BridgeServer(("127.0.0.1", 0), bridge.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def req(self, path, data=None, token="test-token"):
        r = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(data).encode() if data is not None else None,
            headers={"X-Token": token, "Content-Type": "application/json"},
            method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_daemon_threads(self):
        self.assertTrue(bridge.BridgeServer.daemon_threads)

    def test_auth_and_validation_400(self):
        self.assertEqual(self.req("/health", token="wrong")[0], 401)
        code, _ = self.req("/tap", {"x": 9999, "y": 1})
        self.assertEqual(code, 400)
        code, _ = self.req("/ocr?region=700,0,100,100")
        self.assertEqual(code, 400)

    def test_tap_failure_not_faked(self):
        with mock.patch.object(bridge.subprocess, "run",
                               fake_run_factory(rc=1)):
            code, body = self.req("/tap", {"x": 60, "y": 248})
        self.assertEqual(code, 502)
        self.assertEqual(body["rc"], 1)

    def test_tap_timeout_504(self):
        def boom(cmd, capture_output=True, timeout=None):
            raise subprocess.TimeoutExpired(cmd, timeout)
        with mock.patch.object(bridge.subprocess, "run", boom):
            code, body = self.req("/tap", {"x": 60, "y": 248})
        self.assertEqual(code, 504)
        self.assertTrue(body["timeout"])

    def test_health_ok(self):
        with mock.patch.object(bridge.subprocess, "run", fake_run_factory()):
            code, body = self.req("/health")
        self.assertEqual((code, body["ok"]), (200, True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
