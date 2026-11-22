"""Network sentinel: outages are recorded durably and reported once the link is back; unknown APs alert."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("qf_network_sentinel", ROOT / "scripts" / "qf_network_sentinel.py")
ns = importlib.util.module_from_spec(_spec)
sys.modules["qf_network_sentinel"] = ns
_spec.loader.exec_module(ns)

UP = {"route": True, "internet": True, "tailscale": True}
DOWN = {"route": False, "internet": False, "tailscale": False}
AP = {"ssid": "bae", "bssid": "a4:99:a8:7e:93:a6"}


class Box:
    def __init__(self):
        self.sent = []
        self.fail_sends = False

    def send(self, text):
        if self.fail_sends:
            raise OSError("offline")
        self.sent.append(text)


def _run(state_path, seq, box, t0=1000.0, step=10.0):
    s = ns.Sentinel(state_path, sender=box.send, down_after=2)
    t = t0
    for probe, ap in seq:
        s.tick(probe, ap, now=t)
        t += step
    return s


def test_short_blip_below_threshold_is_ignored(tmp_path):
    box = Box()
    _run(tmp_path / "s.json", [(UP, AP), (DOWN, AP), (UP, AP)], box)
    assert not [m for m in box.sent if "outage" in m.lower()]


def test_outage_reported_on_recovery_with_duration_and_failed_checks(tmp_path):
    box = Box()
    _run(tmp_path / "s.json", [(UP, AP), (DOWN, AP), (DOWN, AP), (DOWN, AP), (UP, AP)], box)
    msg = [m for m in box.sent if "outage" in m.lower()]
    assert len(msg) == 1 and "30 s" in msg[0] and "internet" in msg[0]


def test_outage_survives_restart_and_is_reported_later(tmp_path):
    box = Box()
    p = tmp_path / "s.json"
    _run(p, [(UP, AP), (DOWN, AP), (DOWN, AP)], box)          # sentinel dies mid-outage
    _run(p, [(UP, AP)], box, t0=1100.0)                        # new process, link is back
    assert len([m for m in box.sent if "outage" in m.lower()]) == 1


def test_unsent_alert_is_retried_until_delivered(tmp_path):
    box = Box()
    p = tmp_path / "s.json"
    s = ns.Sentinel(p, sender=box.send, down_after=2)
    for i, probe in enumerate([UP, DOWN, DOWN]):
        s.tick(probe, AP, now=1000 + 10 * i)
    box.fail_sends = True
    s.tick(UP, AP, now=1030)          # recovery, but Telegram unreachable
    assert not box.sent
    box.fail_sends = False
    s.tick(UP, AP, now=1040)          # next tick delivers the queued alert
    assert len([m for m in box.sent if "outage" in m.lower()]) == 1


def test_unknown_access_point_alerts_once(tmp_path):
    box = Box()
    evil = {"ssid": "bae", "bssid": "de:ad:be:ef:00:01"}
    _run(tmp_path / "s.json", [(UP, AP), (UP, evil), (UP, evil)], box)
    alerts = [m for m in box.sent if "new access point" in m.lower()]
    assert len(alerts) == 1 and "de:ad:be:ef:00:01" in alerts[0]


def test_first_run_learns_current_ap_without_alerting(tmp_path):
    box = Box()
    _run(tmp_path / "s.json", [(UP, AP)], box)
    assert not box.sent
