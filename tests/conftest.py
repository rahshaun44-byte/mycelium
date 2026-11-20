"""Suite-wide test isolation.

Governance audit writes must never reach the live `qf_governance_audit` table from tests.
`src.legal_governance.evaluate_operation_authorization` calls `record_governance_audit` on
every decision path, and qf-bot binds the same function at import. Until this fixture
existed, every full run appended fixture decisions (destructive_wipe, QUARANTINE, REVOKED...)
to production audit storage.

The fixture rebinds the writer, in every already-imported module that holds it, to an
in-memory recorder. Tests can inspect what would have been written through the
`governance_audit_events` fixture. A test that imported the real function by name (the
writer's own unit test) keeps that reference and must mock the connection itself.
"""
from __future__ import annotations

import sys
from typing import Any, Dict, List

import pytest

_AUDIT_HOLDERS = (
    "src.legal_governance",
    "mcp_layer.qf_bot.bot_server",
    "qf_bot.bot_server",
    "api_node.main",
)


@pytest.fixture(autouse=True)
def governance_audit_events(monkeypatch) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []

    def _record(**kwargs: Any) -> bool:
        events.append(kwargs)
        return True

    for name in _AUDIT_HOLDERS:
        module = sys.modules.get(name)
        if module is not None and hasattr(module, "record_governance_audit"):
            monkeypatch.setattr(module, "record_governance_audit", _record)
    return events
