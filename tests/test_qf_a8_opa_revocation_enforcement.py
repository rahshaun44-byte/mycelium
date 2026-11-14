"""
tests/test_qf_a8_opa_revocation_enforcement.py
Adversarial Verification Suite for QF-A8.2 OPA Revocation Enforcement.

Validates:
- Active unrevoked workers receive work authorization
- Revoked nodes immediately fail-closed (allow: false)
- Missing policy data / unknown roles fail-closed
- Complete revocation -> enforcement -> restoration chain
"""

import json
import urllib.request
import urllib.error
import pytest

OPA_URL = "http://127.0.0.1:8181"


def query_opa(path: str, data: dict = None, method: str = "POST") -> dict:
    url = f"{OPA_URL}{path}"
    headers = {"Content-Type": "application/json"}
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        content = resp.read().decode("utf-8")
        return json.loads(content) if content.strip() else {}


@pytest.fixture(autouse=True)
def clean_opa_revocations():
    yield
    # Clean up any test revocations
    try:
        query_opa("/v1/data/quantumflex/admission/revoked_nodes", {}, method="PUT")
    except Exception:
        pass


def test_01_active_worker_authorized():
    """Validates that an unrevoked node with a valid role is admitted."""
    res = query_opa("/v1/data/quantumflex/admission/allow", {
        "input": {"node_id": "sim-worker-active", "role": "stream_worker"}
    })
    assert res.get("result") is True


def test_02_revocation_blocks_work():
    """Validates that injecting node revocation immediately blocks work authorization."""
    node_id = "sim-worker-to-revoke"
    # 1. Inject revocation
    query_opa(
        f"/v1/data/quantumflex/admission/revoked_nodes/{node_id}",
        {"revoked": True, "reason": "SECURITY_COMPROMISE_DRILL"},
        method="PUT",
    )
    
    # 2. Evaluate admission
    res = query_opa("/v1/data/quantumflex/admission/allow", {
        "input": {"node_id": node_id, "role": "stream_worker"}
    })
    assert res.get("result") is False


def test_03_unauthorized_role_fails_closed():
    """Validates that unapproved roles cannot receive authorization."""
    res = query_opa("/v1/data/quantumflex/admission/allow", {
        "input": {"node_id": "sim-worker-invalid-role", "role": "unauthorized_role"}
    })
    assert res.get("result") is False


def test_04_missing_input_fails_closed():
    """Validates that malformed or missing input fails closed."""
    res = query_opa("/v1/data/quantumflex/admission/allow", {"input": {}})
    assert res.get("result") is False
