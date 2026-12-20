# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Control OBS via WebSocket v5 on a dedicated thread. Handle authentication and reconnection,
send only the latest requested scene when it differs from OBS, and poll once a second to
detect manual cuts and disconnections.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

RECONNECT_S = 2.0
POLL_S = 1.0
TIMEOUT_S = 3.0


class ObsError(Exception):
    pass


@dataclass
class ObsStatus:
    state: str = "off"           # off | connecting | connected | error
    message: str = ""           # Error or connection address, empty on success
    scene: str = ""              # Current OBS program scene
    scenes: list[str] = field(default_factory=list)


# ------------------------------------------------------------- websocket

class _Socket:
    """Minimal RFC 6455 client for text, ping, pong and close frames."""

    def __init__(self, host: str, port: int) -> None:
        self.s = socket.create_connection((host, port), timeout=TIMEOUT_S)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                        f"Sec-WebSocket-Protocol: obswebsocket.json\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ObsError("not a websocket server")

    def _fill(self) -> None:
        chunk = self.s.recv(65536)
        if not chunk:
            raise ObsError("connection closed")
        self.buf += chunk

    def _take(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode: int, data: bytes) -> None:
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack(">BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack(">BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            hdr = struct.pack(">BBQ", 0x80 | opcode, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.s.sendall(hdr + mask + masked)

    def send(self, obj: dict) -> None:
        self._send_frame(0x1, json.dumps(obj).encode())

    def recv(self) -> dict:
        while True:
            b1, b2 = self._take(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._take(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._take(8))[0]
            data = self._take(n)
            op = b1 & 0x0F
            if op == 0x1:
                return json.loads(data)
            if op == 0x9:
                self._send_frame(0xA, data)       # ping -> pong
            elif op == 0x8:
                raise ObsError("closed by OBS" + (f": {data[2:].decode(errors='replace')}" if len(data) > 2 else ""))

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


class _Connection:
    """Authenticate if required and issue OBS WebSocket requests."""

    def __init__(self, host: str, port: int, password: str) -> None:
        self.ws = _Socket(host, port)
        self._id = 0
        try:
            hello = self.ws.recv()["d"]
            ident: dict = {"rpcVersion": 1, "eventSubscriptions": 0}
            auth = hello.get("authentication")
            if auth:
                if not password:
                    raise ObsError("OBS wants a password")
                secret = base64.b64encode(hashlib.sha256((password + auth["salt"]).encode()).digest()).decode()
                ident["authentication"] = base64.b64encode(
                    hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            self.ws.send({"op": 1, "d": ident})
            if self.ws.recv().get("op") != 2:
                raise ObsError("login failed")
        except ObsError as ex:
            self.ws.close()
            # OBS closes with code 4009 on authentication failure.
            raise ObsError("wrong password" if "Authentication" in str(ex) or "4009" in str(ex) else str(ex))
        except Exception:
            self.ws.close()
            raise

    def request(self, rtype: str, data: Optional[dict] = None) -> dict:
        self._id += 1
        rid = str(self._id)
        self.ws.send({"op": 6, "d": {"requestType": rtype, "requestId": rid, "requestData": data or {}}})
        while True:
            m = self.ws.recv()
            if m.get("op") == 7 and m["d"].get("requestId") == rid:
                st = m["d"]["requestStatus"]
                if not st.get("result"):
                    raise ObsError(st.get("comment") or f"{rtype} failed ({st.get('code')})")
                return m["d"].get("responseData") or {}

    def close(self) -> None:
        self.ws.close()


# Client

def _read_scenes(conn: _Connection) -> tuple[str, list[str]]:
    data = conn.request("GetSceneList")
    names = [s["sceneName"] for s in reversed(data.get("scenes", []))]
    return data.get("currentProgramSceneName") or "", names


class ObsClient:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._target: tuple[str, int, str] = ("", 0, "")   # Host, port and password. An empty host disables the connection.
        self._want: Optional[str] = None
        self._st = ObsStatus()
        self._thread = threading.Thread(target=self._run, name="CakeCam-OBS", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=TIMEOUT_S + 1)

    def configure(self, host: str, port: int, password: str, enabled: bool = True) -> None:
        target = (host.strip(), port, password) if enabled and host.strip() else ("", 0, "")
        with self._lock:
            if target == self._target:
                return
            self._target = target
        self._wake.set()

    def set_scene(self, name: Optional[str]) -> None:
        """Set the target scene. None suspends switching."""
        with self._lock:
            if name == self._want:
                return
            self._want = name
        self._wake.set()

    def status(self) -> ObsStatus:
        with self._lock:
            return ObsStatus(self._st.state, self._st.message, self._st.scene, list(self._st.scenes))

    def _set(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self._st, k, v)

    def _run(self) -> None:
        conn: Optional[_Connection] = None
        conn_target = None
        next_try = 0.0
        next_poll = 0.0
        current = ""
        failed = None          # Wait for the requested scene to appear.
        while not self._stop.is_set():
            with self._lock:
                target, want = self._target, self._want
            if target != conn_target:          # Retry immediately after endpoint or password changes.
                if conn is not None:
                    conn.close()
                    conn = None
                conn_target = target
                next_try = 0.0
            if not target[0]:
                self._set(state="off", message="", scene="", scenes=[])
                self._wake.wait(0.5)
                self._wake.clear()
                continue
            now = time.monotonic()
            if conn is None:
                if now < next_try:
                    self._wake.wait(min(next_try - now, 0.5))
                    self._wake.clear()
                    continue
                self._set(state="connecting", message=f"{target[0]}:{target[1]}")
                try:
                    conn = _Connection(*target)
                    failed = None
                    current, names = _read_scenes(conn)
                    next_poll = time.monotonic() + POLL_S
                    self._set(state="connected", message="", scene=current, scenes=names)
                    print(f"OBS connected ({target[0]}:{target[1]}), scene {current}")
                except (OSError, ObsError, ValueError, KeyError) as ex:
                    if conn is not None:
                        conn.close()
                        conn = None
                    msg = "OBS not running or WebSocket server off" if isinstance(ex, ConnectionRefusedError) else str(ex)
                    self._set(state="error", message=msg, scene="")
                    next_try = time.monotonic() + RECONNECT_S
                    continue
            try:
                if failed and want != failed:
                    failed = None
                    self._set(message="")
                if want and want != current and not failed:
                    try:
                        conn.request("SetCurrentProgramScene", {"sceneName": want})
                        current = want
                        failed = None
                        self._set(scene=current, message="")
                        print(f"OBS scene -> {want}")
                    except ObsError as ex:      # A missing scene does not imply a lost connection.
                        failed = want
                        self._set(message=str(ex))
                        print(f"WARNING: OBS: {ex}")
                if time.monotonic() >= next_poll:
                    next_poll = time.monotonic() + POLL_S
                    if failed:
                        # Refresh the scene list until the target exists.
                        current, names = _read_scenes(conn)
                        self._set(scene=current, scenes=names)
                        if failed in names or failed == current:
                            failed = None
                            self._set(message="")
                            continue  # Read the latest target immediately before switching.
                    else:
                        current = conn.request("GetCurrentProgramScene").get("currentProgramSceneName", "")
                        self._set(scene=current)
            except (OSError, ObsError, ValueError, KeyError) as ex:
                print(f"WARNING: OBS connection lost: {ex}")
                conn.close()
                conn = None
                self._set(state="error", message=f"connection lost: {ex}", scene="")
                next_try = time.monotonic() + RECONNECT_S
                continue
            self._wake.wait(0.2)
            self._wake.clear()
        if conn is not None:
            conn.close()
