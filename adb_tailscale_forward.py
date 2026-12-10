#!/usr/bin/env python3
"""Forward a local TCP port to an Android phone's ADB port via Tailscale.

The Muse VM reaches the tailnet only through an HTTP CONNECT proxy
(HTTPS_PROXY with the port swapped to 3130, per the Tailscale connector
doc). adb cannot use a proxy itself, so this script listens locally and
relays each connection through that proxy to <phone-tailnet-ip>:<adb-port>.

Usage:
    python3 adb_tailscale_forward.py <phone-tailnet-ip> <adb-port> [local-port]

Then, in another shell:
    adb pair 127.0.0.1:<local-port> <pairing-code>   # pairing port
    adb connect 127.0.0.1:<local-port>               # connect port

Wireless debugging uses two different ports: one for pairing (shown with
the pairing code) and one for connecting (shown on the wireless debugging
screen). Run one forwarder per port, or restart it with the other port.

Credentials for the proxy are read from the HTTPS_PROXY environment
variable at runtime and are never printed or stored.
"""

import base64
import os
import select
import socket
import sys
import threading
import time
from urllib.parse import urlparse


def proxy_endpoint() -> tuple[str, int, str | None]:
    raw = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if not raw:
        raise SystemExit("HTTPS_PROXY is not set; cannot reach the tailnet proxy")
    parsed = urlparse(raw)
    if not parsed.hostname:
        raise SystemExit("HTTPS_PROXY has no host")
    # Tailscale tunnel proxy: same host/credentials, port 3130.
    auth = None
    if parsed.username:
        creds = f"{parsed.username}:{parsed.password or ''}"
        auth = base64.b64encode(creds.encode()).decode()
    return parsed.hostname, 3130, auth


def connect_via_proxy(target_host: str, target_port: int) -> socket.socket:
    proxy_host, proxy_port, auth = proxy_endpoint()
    sock = socket.create_connection((proxy_host, proxy_port), timeout=20)
    lines = [
        f"CONNECT {target_host}:{target_port} HTTP/1.1",
        f"Host: {target_host}:{target_port}",
    ]
    if auth:
        lines.append(f"Proxy-Authorization: Basic {auth}")
    lines.append("")
    lines.append("")
    sock.sendall("\r\n".join(lines).encode())
    response = b""
    while b"\r\n\r\n" not in response:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("proxy closed the connection during CONNECT")
        response += chunk
        if len(response) > 65536:
            raise ConnectionError("proxy CONNECT response too large")
    status_line = response.split(b"\r\n", 1)[0].decode(errors="replace")
    if " 200 " not in status_line and not status_line.endswith(" 200"):
        raise ConnectionError(f"proxy CONNECT failed: {status_line}")
    return sock


def relay(a: socket.socket, b: socket.socket) -> None:
    sockets = [a, b]
    try:
        while True:
            readable, _, _ = select.select(sockets, [], [], 120)
            if not readable:
                break
            for src in readable:
                data = src.recv(65536)
                if not data:
                    return
                dst = b if src is a else a
                dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in sockets:
            try:
                s.close()
            except OSError:
                pass


def handle(client: socket.socket, target_host: str, target_port: int) -> None:
    try:
        upstream = connect_via_proxy(target_host, target_port)
    except Exception as exc:  # noqa: BLE001 - report and drop the client
        print(f"upstream connect failed: {exc}", file=sys.stderr)
        client.close()
        return
    relay(client, upstream)


def main() -> int:
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        return 2
    target_host = sys.argv[1]
    target_port = int(sys.argv[2])
    local_port = int(sys.argv[3]) if len(sys.argv) == 4 else 15555

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", local_port))
    server.listen(16)
    print(
        f"forwarding 127.0.0.1:{local_port} -> {target_host}:{target_port} "
        "via Tailscale proxy (Ctrl-C to stop)",
        flush=True,
    )
    try:
        while True:
            try:
                client, _ = server.accept()
            except OSError as exc:
                # A transient accept failure (e.g. EMFILE) must not kill the
                # forwarder silently; log and keep listening.
                print(f"accept failed: {exc}; continuing", file=sys.stderr, flush=True)
                time.sleep(1)
                continue
            threading.Thread(
                target=handle, args=(client, target_host, target_port), daemon=True
            ).start()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
