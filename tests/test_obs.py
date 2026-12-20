# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test OBS WebSocket v5 without a network or OBS instance."""

import time
from unittest.mock import Mock

import pytest

from cakecam import obs


def test_login_and_scene_request(monkeypatch):
    ws = Mock()
    monkeypatch.setattr(obs, "_Socket", lambda host, port: ws)
    ws.recv.side_effect = [
        {"op": 0, "d": {"authentication": {"salt": "test-salt", "challenge": "challenge"}}},
        {"op": 2},
        {"op": 7, "d": {"requestId": "other"}},
        {"op": 7, "d": {"requestId": "1", "requestStatus": {"result": True},
                        "responseData": {"currentProgramSceneName": "Main"}}},
        {"op": 7, "d": {"requestId": "2", "requestStatus": {"result": False, "comment": "Missing"}}},
    ]
    conn = obs._Connection("localhost", 4455, "demo-password")
    ws.send.assert_called_once_with({"op": 1, "d": {
        "rpcVersion": 1, "eventSubscriptions": 0,
        "authentication": "m+SLWbgQt7xgMUyqIBmEE4VpJgpRFccHCplDmpxJqqE=",
    }})
    assert conn.request("GetCurrentProgramScene") == {"currentProgramSceneName": "Main"}
    with pytest.raises(obs.ObsError, match="Missing"):
        conn.request("SetCurrentProgramScene", {"sceneName": "AICam_1"})
    ws.send.assert_called_with({"op": 6, "d": {
        "requestType": "SetCurrentProgramScene", "requestId": "2",
        "requestData": {"sceneName": "AICam_1"},
    }})


def test_failed_login_closes_socket(monkeypatch):
    ws = Mock()
    monkeypatch.setattr(obs, "_Socket", lambda host, port: ws)
    ws.recv.side_effect = [{"op": 0, "d": {}}, obs.ObsError("Authentication failed (4009)")]
    with pytest.raises(obs.ObsError, match="wrong password"):
        obs._Connection("localhost", 4455, "wrong")
    ws.close.assert_called_once()


class FakeObs:
    def __init__(self):
        self.scenes = ["Main"]
        self.current = "Main"
        self.switches = []
        self.polls = 0
        self.closed = False

    def request(self, kind, data=None):
        if kind == "GetSceneList":
            self.polls += 1
            return {"scenes": [{"sceneName": s} for s in reversed(self.scenes)],
                    "currentProgramSceneName": self.current}
        if kind == "GetCurrentProgramScene":
            self.polls += 1
            return {"currentProgramSceneName": self.current}
        assert kind == "SetCurrentProgramScene"
        scene = data["sceneName"]
        self.switches.append(scene)
        if scene not in self.scenes:
            raise obs.ObsError("Missing")
        self.current = scene
        return {}

    def close(self):
        self.closed = True


def wait_until(condition):
    deadline = time.monotonic() + 3
    while not condition():
        assert time.monotonic() < deadline, "Timed out waiting for the OBS client"
        time.sleep(0.01)


@pytest.fixture
def client(monkeypatch):
    server = FakeObs()
    monkeypatch.setattr(obs, "_Connection", lambda *args: server)
    monkeypatch.setattr(obs, "POLL_S", 0.05)
    monkeypatch.setattr(obs, "RECONNECT_S", 0.05)
    client = obs.ObsClient()
    client.start()
    try:
        yield client, server
    finally:
        client.stop()
        assert not client._thread.is_alive()


def test_missing_scene_appears_without_reconnect(client):
    api, server = client
    api.set_scene("AICam_1")
    api.configure("localhost", 4455, "")
    wait_until(lambda: api.status().message == "Missing")
    polls = server.polls
    wait_until(lambda: server.polls > polls)
    assert server.switches == ["AICam_1"]  # Do not repeat requests for a missing scene.

    server.scenes.append("AICam_1")
    wait_until(lambda: api.status().scene == "AICam_1")
    assert not api.status().message and not server.closed
    assert api.status().scenes == server.scenes
    assert server.switches == ["AICam_1", "AICam_1"]


def test_cancel_missing_scene(client):
    api, server = client
    api.set_scene("AICam_1")
    api.configure("localhost", 4455, "")
    wait_until(lambda: api.status().message == "Missing")
    api.set_scene(None)
    wait_until(lambda: not api.status().message)
    server.scenes.append("AICam_1")
    polls = server.polls
    wait_until(lambda: server.polls > polls)
    assert server.current == "Main" and server.switches == ["AICam_1"]


def test_new_target_replaces_missing_scene(client):
    api, server = client
    server.scenes.append("AICam_2")
    api.set_scene("AICam_1")
    api.configure("localhost", 4455, "")
    wait_until(lambda: api.status().message == "Missing")
    api.set_scene("AICam_2")
    wait_until(lambda: api.status().scene == "AICam_2")
    assert not api.status().message

    # A late scene must not override the latest director decision.
    server.scenes.append("AICam_1")
    polls = server.polls
    wait_until(lambda: server.polls > polls)
    assert server.switches == ["AICam_1", "AICam_2"]


def test_reconnect_keeps_requested_scene(client, monkeypatch):
    api, server = client
    server.scenes.append("AICam_2")
    first = Mock()
    first.request.side_effect = ConnectionResetError()
    factory = Mock(side_effect=[first, server])
    monkeypatch.setattr(obs, "_Connection", factory)
    api.set_scene("AICam_2")
    api.configure("localhost", 4455, "")
    wait_until(lambda: api.status().scene == "AICam_2")
    first.close.assert_called_once()
    assert factory.call_count == 2
    api.configure("localhost", 4455, "", enabled=False)
    wait_until(lambda: api.status().state == "off")
    assert server.closed and server.switches == ["AICam_2"]
