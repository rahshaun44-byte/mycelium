"""Bridge from verified telemetry to the C++ evidence engine (Kafka hardening Phase 2, part 3).

For each pulse the consumer has verified and stored, the bridge sends the engine line
    TELEMETRY|<event_id>|<canonical pulse JSON>|<signature hex>
over the engine's mTLS + Ed25519 IPC socket. The engine checks the same signature again against
its own file-pinned harvester key, journals the commitment durably, and only then ACKs.

Outcomes:
  anchored             engine accepted; its new state root is recorded via record_anchor()
  anchored_unrecorded  engine accepted but recording the root failed (reported, not retried)
  duplicate            engine already holds this event (earlier attempt succeeded)
  queued               engine unreachable or not ready: line kept in a durable 0600 outbox and
                       retried before the next submission, oldest first
  rejected             engine refused the signature: permanent, logged, never retried

Telemetry never waits on the engine: a down engine only grows the outbox (bounded).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Callable, Mapping

from src.telemetry_signing import engine_line

logger = logging.getLogger("qf-ledger-bridge")

ACCEPTED = "ACK|EVIDENCE_ACCEPTED"
DUPLICATE_MARK = "overwrite locked evidence"
# Engine states that will clear on their own (key not loaded yet, journal recovering).
TRANSIENT_MARKS = ("missing harvester public key", "journal not open", "journal unavailable")


class LedgerBridge:
    def __init__(self, send: Callable[[str], str], outbox_path: str | Path,
                 record_anchor: Callable[[str, str], None], max_outbox: int = 50000,
                 max_flush: int = 200):
        self._send = send
        self._outbox = Path(outbox_path)
        self._record = record_anchor
        self._max_outbox = max_outbox
        self._max_flush = max_flush

    # -- public -------------------------------------------------------------------------
    def submit(self, envelope: Mapping[str, str]) -> str:
        self.flush_outbox()
        line = engine_line(envelope)
        result = self._try(envelope["event_id"], line)
        if result == "queued":
            self._enqueue(envelope["event_id"], line)
        return result

    def flush_outbox(self) -> int:
        """Retry queued lines oldest-first. Stops at the first still-transient failure so order
        is preserved. Returns how many left the outbox."""
        items = self._read_outbox()
        if not items:
            return 0
        done = 0
        remaining = []
        stalled = False
        for item in items:
            if stalled or done >= self._max_flush:
                remaining.append(item)
                continue
            result = self._try(item["event_id"], item["line"], retry=True)
            if result == "queued":
                stalled = True
                remaining.append(item)
            else:
                done += 1
        self._write_outbox(remaining)
        if done:
            logger.info(f"[LEDGER] outbox flushed {done}, {len(remaining)} still queued")
        return done

    # -- internals ----------------------------------------------------------------------
    def _try(self, event_id: str, line: str, retry: bool = False) -> str:
        try:
            resp = self._send(line).strip()
        except OSError as e:
            if not retry:  # a retry of an already-queued line stays queued; say so once, not per pulse
                logger.warning(f"[LEDGER] engine unreachable ({type(e).__name__}); queueing {event_id}")
            return "queued"
        if resp == ACCEPTED:
            try:
                status = self._send("STATUS").strip()
                root = status.split("|")[-1] if status.startswith("ACK|ACTIVE|") else ""
                self._record(event_id, root)
                return "anchored"
            except Exception as e:  # noqa: BLE001 - the engine already holds it; do not re-queue
                logger.error(f"[LEDGER] {event_id} anchored in the engine but the root was not "
                             f"recorded: {type(e).__name__}: {e}")
                return "anchored_unrecorded"
        if DUPLICATE_MARK in resp:
            return "duplicate"
        if any(m in resp for m in TRANSIENT_MARKS):
            if not retry:
                logger.warning(f"[LEDGER] engine not ready ({resp}); queueing {event_id}")
            return "queued"
        logger.error(f"[SECURITY] engine refused evidence {event_id}: {resp}")
        return "rejected"

    def _read_outbox(self) -> list[dict]:
        if not self._outbox.exists():
            return []
        items = []
        for raw in self._outbox.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(raw)
                if isinstance(item, dict) and "line" in item and "event_id" in item:
                    items.append(item)
            except json.JSONDecodeError:
                logger.error("[LEDGER] skipping unreadable outbox line")
        return items

    def _write_outbox(self, items: list[dict]) -> None:
        if not items:
            if self._outbox.exists():
                self._outbox.unlink()
            return
        tmp = self._outbox.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(item) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._outbox)

    def _enqueue(self, event_id: str, line: str) -> None:
        items = self._read_outbox()
        items.append({"event_id": event_id, "line": line})
        if len(items) > self._max_outbox:
            dropped = len(items) - self._max_outbox
            logger.error(f"[LEDGER] outbox full; dropping {dropped} oldest unanchored pulse(s)")
            items = items[dropped:]
        self._write_outbox(items)
