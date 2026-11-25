"""One-tap operations for Athena Pocket. A fixed allowlist; the owner taps, the model never does.

Never here: the engine, amara-matrix and opa-immune (they need the ordered restart and the
provenance gate, see CLAUDE.md "Seal & restart"), and athena-pocket itself (it would cut off
the reply). Every action is appended to a 0600 log.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
STATE = Path.home() / ".local/state/quantum-flex-mycelium"

# unit -> label shown on the phone
RESTARTABLE: Dict[str, str] = {
    "athena-node": "Athena",
    "qf-bot": "Cockpit (qf-bot)",
    "amara-dashboard": "Dashboard",
    "api-node": "API node",
    "qf-monitor": "Monitor",
    "qf-kafka-consumer": "Kafka consumer",
    "qf-kafka-telemetry": "Kafka producer",
    "swarm-worker": "Swarm worker",
    "qflex-mcp": "MCP gateway",
    "qf-alert-watch": "Alert watch",
}
WATCHED: List[str] = ["quantum-flex-engine-mycelium", "amara-matrix", "opa-immune", "athena-pocket",
                      *RESTARTABLE.keys(), "immune-daemon", "qf-telegram-alert-router", "qf-tripwire",
                      "qf-network-sentinel", "quantumflex-monitor"]

Runner = Callable[..., Tuple[int, str]]


def _run(argv: List[str], timeout: int = 60) -> Tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, f"{type(e).__name__}: {e}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def real_status_probe() -> List[Dict[str, Any]]:
    """Read-only checks beyond unit states. Each check reports its own failure."""
    checks: List[Dict[str, Any]] = []

    def add(name, fn):
        t = time.perf_counter()
        try:
            ok, detail = fn()
        except Exception as e:  # noqa: BLE001 - a failing probe is a failed check, shown to the owner
            ok, detail = False, f"{type(e).__name__}: {e}"
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:200],
                       "ms": round(1000 * (time.perf_counter() - t))})

    def engine():
        import sys
        sys.path.insert(0, str(REPO))
        from src.engine_ipc import make_engine_sender
        r = make_engine_sender()("STATUS")
        return r.startswith("ACK|ACTIVE|"), r.split("|")[1] if "|" in r else r

    def seal():
        rc, out = _run(["python3", str(REPO / "scripts/qf_production_01_ceremony.py"), "--verify-seal"], 90)
        ok = rc == 0 and "verified" in out.lower()
        return ok, "23 artifacts match" if ok else (out.splitlines()[-1] if out else f"exit {rc}")

    def telemetry():
        rc, out = _run(["podman", "exec", "amara-matrix", "psql", "-U", "rocky", "-d", "telemetry", "-At", "-c",
                        "select extract(epoch from now()-max(timestamp))::int from telemetry_log "
                        "where event_id is not null"], 20)
        age = int(out.strip()) if rc == 0 and out.strip().lstrip("-").isdigit() else None
        return (age is not None and age < 300), (f"last signed pulse {age} s ago" if age is not None else out)

    def pixel():
        with urllib.request.urlopen("http://127.0.0.1:9001/api/v1/telemetry/beacon/status", timeout=5) as r:
            b = json.loads(r.read())
        return b.get("state") == "healthy", f"{b.get('state')}, seen {b.get('age_s')} s ago"

    def training():
        st = json.loads((Path.home() / "qf-private/athena-training/status.json").read_text())
        v = (st.get("scores") or {}).get("eval_v4") or {}
        return st.get("ok"), (f"{st.get('ran_at', '')[:16]} · right doc first {round(100 * v['hit@1'])}%"
                              if v else st.get("error", "no score"))

    def disk():
        u = shutil.disk_usage("/")
        pct = round(100 * u.used / u.total)
        return pct < 85, f"{pct}% used, {u.free // 2**30} GiB free"

    add("Engine", engine)
    add("Seal", seal)
    add("Telemetry", telemetry)
    add("Pixel beacon", pixel)
    add("Training cycle", training)
    add("Disk", disk)
    return checks


@dataclass
class Actions:
    run: Runner = _run
    log_file: Path = STATE / "athena_pocket_actions.jsonl"
    status_probe: Callable[[], List[Dict[str, Any]]] = real_status_probe

    def _log(self, row: Dict[str, Any]) -> None:
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.log_file, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": _now(), **row}) + "\n")

    def catalog(self) -> Dict[str, Any]:
        return {
            "actions": [
                {"id": "health", "label": "Health check", "detail": "Engine, seal, telemetry, Pixel, services. Read-only."},
                {"id": "restart", "label": "Restart a service", "detail": "Only the services listed below."},
                {"id": "training", "label": "Run training now", "detail": "Apply verdicts, harvest ratings, score Athena."},
            ],
            "services": [{"unit": u, "label": label, "state": state} for (u, label), state in
                         zip(RESTARTABLE.items(), self.unit_states(list(RESTARTABLE)))],
        }

    def unit_states(self, units: List[str]) -> List[str]:
        rc, out = self.run(["systemctl", "--user", "is-active", *[f"{u}.service" for u in units]], 15)
        states = out.split("\n") if out else []
        return [(states[i].strip() if i < len(states) else "unknown") for i in range(len(units))]

    def health(self) -> Dict[str, Any]:
        states = self.unit_states(WATCHED)
        down = [u for u, s in zip(WATCHED, states) if s != "active"]
        rc, failed = self.run(["systemctl", "--user", "--failed", "--no-legend", "--plain"], 15)
        failed_units = [l.split()[0] for l in failed.splitlines() if l.strip()]
        checks = [{"name": "Services", "ok": not down and not failed_units,
                   "detail": (f"{len(WATCHED)} running" if not down else "not running: " + ", ".join(down))
                   + (f"; failed: {', '.join(failed_units)}" if failed_units else "")}]
        checks += self.status_probe()
        ok = all(c["ok"] for c in checks)
        self._log({"action": "health", "ok": ok, "failed": [c["name"] for c in checks if not c["ok"]]})
        return {"ok": ok, "checks": checks, "at": _now()}

    def restart(self, target: Optional[str]) -> Dict[str, Any]:
        if target not in RESTARTABLE:
            raise ValueError("That service is not on the restart list")
        rc, out = self.run(["systemctl", "--user", "restart", "--no-block", f"{target}.service"], 20)
        self._log({"action": "restart", "target": target, "rc": rc})
        return {"ok": rc == 0, "target": target, "label": RESTARTABLE[target],
                "detail": "Restart requested" if rc == 0 else out[:200]}

    def training(self) -> Dict[str, Any]:
        rc, out = self.run(["systemctl", "--user", "start", "--no-block", "athena-training-cycle.service"], 20)
        self._log({"action": "training", "rc": rc})
        return {"ok": rc == 0, "detail": "Training cycle started; results appear in Train in about a minute"
                if rc == 0 else out[:200]}
