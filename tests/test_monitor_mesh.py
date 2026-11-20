"""monitor_mesh must observe the perimeter, never re-arm it.

An operator (or ForensicLockdown) may stop Tailscale deliberately to isolate the
host. The monitor must report that as an alert and must not run `tailscale up`:
recovery never grants authority.
"""
import json
import subprocess

import pytest

import monitor_mesh


def _status(backend_state, online=True):
    return subprocess.CompletedProcess(
        args=["tailscale", "status", "--json"],
        returncode=0,
        stdout=json.dumps({"BackendState": backend_state, "Self": {"Online": online}}),
        stderr="",
    )


class _Calls(list):
    result = None


@pytest.fixture
def calls(monkeypatch):
    seen = _Calls()

    def fake_run(cmd, *args, **kwargs):
        seen.append(list(cmd))
        return seen.result

    monkeypatch.setattr(monitor_mesh.subprocess, "run", fake_run)
    return seen


def test_stopped_tailscale_is_alert_and_not_restarted(calls):
    calls.result = _status("Stopped", online=False)
    ok, msg = monitor_mesh.check_tailscale()
    assert ok is False
    assert "Stopped" in msg
    assert all(cmd[:2] != ["tailscale", "up"] for cmd in calls), calls


def test_running_online_is_healthy(calls):
    calls.result = _status("Running", online=True)
    ok, _ = monitor_mesh.check_tailscale()
    assert ok is True
    assert calls == [["tailscale", "status", "--json"]]


def test_running_offline_is_alert(calls):
    calls.result = _status("Running", online=False)
    ok, _ = monitor_mesh.check_tailscale()
    assert ok is False
