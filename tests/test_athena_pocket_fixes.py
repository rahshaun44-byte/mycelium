"""Owner fixes: an approved ✏️ fix is queued (Pocket), then applied by the owner as role rocky.

Trust rules under test:
- Only the owner can approve or reject, and an approval binds to the sha256 of the exact fix text.
- Pocket never writes the registry or Athena's store; it only appends to the approvals queue.
- The apply step registers sha256 of the exact text it ingested, and never repeats a step it has
  already logged as done.
"""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from ai_training.pocket import fixes
from ai_training.pocket.actions import Actions
from ai_training.pocket.pocket_server import PocketConfig, create_app

OWNER = "owner@github"
H = {"Tailscale-User-Login": OWNER}


def _sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _read(path):
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


EX = {"type": "exchange", "exchange_id": "e1", "at": "2026-11-25T10:00:00+00:00",
      "question": "Which port does the engine use?", "answer": "9443", "sources": ["CLAUDE.md"]}
FIX = {"type": "feedback", "exchange_id": "e1", "at": "2026-11-25T10:01:00+00:00", "rating": "down",
       "reviewer": "owner", "status": "proposed", "correction": "The live engine binds 9444 (QF_BIND_PORT)."}


@pytest.fixture
def env(tmp_path):
    fb = tmp_path / "fb.jsonl"
    _write(fb, [EX, FIX])
    (tmp_path / "v3.jsonl").write_text("")
    cfg = PocketConfig(eval_set=tmp_path / "v3.jsonl", review_file=tmp_path / "r.jsonl", feedback_file=fb,
                       training_status=tmp_path / "st.json", owner_login=OWNER, owner_ips=(), snapshot=None,
                       ask_athena=lambda q: {}, db_path=tmp_path / "pocket.db",
                       actions=Actions(run=lambda a, timeout=60: (0, ""), log_file=tmp_path / "a.jsonl",
                                       status_probe=lambda: []),
                       approvals_file=tmp_path / "approvals.jsonl", applied_file=tmp_path / "applied.jsonl")
    return cfg, TestClient(create_app(cfg))


# ---- listing ------------------------------------------------------------------------------

def test_owner_fix_is_listed_as_pending(env):
    cfg, c = env
    r = c.get("api/fixes", headers=H).json()
    [f] = r["fixes"]
    assert f["exchange_id"] == "e1" and f["state"] == "pending"
    assert f["correction"] == FIX["correction"] and f["content_sha256"] == _sha(FIX["correction"])
    assert f["question"] == EX["question"] and f["answer_was"] == "9443"


def test_fix_list_requires_owner(env):
    _, c = env
    assert c.get("api/fixes").status_code == 403


def test_unattributed_fix_is_not_listed(env):
    cfg, c = env
    _write(cfg.feedback_file, [EX, dict(FIX, reviewer="unattributed")])
    assert c.get("api/fixes", headers=H).json()["fixes"] == []


def test_latest_owner_feedback_wins(env):
    cfg, c = env
    _write(cfg.feedback_file, [EX, FIX, dict(FIX, at="2026-11-25T10:05:00+00:00", correction="Port 9444.")])
    [f] = c.get("api/fixes", headers=H).json()["fixes"]
    assert f["correction"] == "Port 9444."


# ---- deciding -----------------------------------------------------------------------------

def test_owner_approval_is_queued_with_exact_text(env):
    cfg, c = env
    r = c.post("api/fixes/e1", json={"decision": "approve", "content_sha256": _sha(FIX["correction"])}, headers=H)
    assert r.status_code == 200
    [row] = _read(cfg.approvals_file)
    assert row["decision"] == "approve" and row["reviewer"] == "owner" and row["via"] == "tailscale-login"
    assert row["correction"] == FIX["correction"] and row["content_sha256"] == _sha(FIX["correction"])
    assert row["question"] == EX["question"]
    assert oct(cfg.approvals_file.stat().st_mode & 0o777) == "0o600"
    assert c.get("api/fixes", headers=H).json()["fixes"][0]["state"] == "approved"


def test_non_owner_cannot_approve(env):
    cfg, c = env
    r = c.post("api/fixes/e1", json={"decision": "approve", "content_sha256": _sha(FIX["correction"])})
    assert r.status_code == 403
    assert not cfg.approvals_file.exists()


def test_approval_of_stale_text_is_refused(env):
    """The owner edited the fix after the phone loaded it: the old hash must not approve the new text."""
    cfg, c = env
    r = c.post("api/fixes/e1", json={"decision": "approve", "content_sha256": _sha("older text")}, headers=H)
    assert r.status_code == 409
    assert not cfg.approvals_file.exists()


def test_edited_fix_returns_to_pending(env):
    cfg, c = env
    c.post("api/fixes/e1", json={"decision": "approve", "content_sha256": _sha(FIX["correction"])}, headers=H)
    _write(cfg.feedback_file, [EX, FIX, dict(FIX, at="2026-11-25T11:00:00+00:00", correction="Port 9444.")])
    assert c.get("api/fixes", headers=H).json()["fixes"][0]["state"] == "pending"


def test_reject_and_unknown(env):
    cfg, c = env
    assert c.post("api/fixes/e1", json={"decision": "reject", "content_sha256": _sha(FIX["correction"])},
                  headers=H).status_code == 200
    assert c.get("api/fixes", headers=H).json()["fixes"][0]["state"] == "rejected"
    assert c.post("api/fixes/nope", json={"decision": "approve", "content_sha256": "0" * 64},
                  headers=H).status_code == 404
    assert c.post("api/fixes/e1", json={"decision": "maybe", "content_sha256": _sha(FIX["correction"])},
                  headers=H).status_code == 400


def test_applied_fix_cannot_be_redecided(env):
    cfg, c = env
    sha = _sha(FIX["correction"])
    c.post("api/fixes/e1", json={"decision": "approve", "content_sha256": sha}, headers=H)
    _write(cfg.applied_file, [{"exchange_id": "e1", "content_sha256": sha, "step": "registered",
                               "notice_sha256": "x" * 64, "at": "t"}])
    assert c.get("api/fixes", headers=H).json()["fixes"][0]["state"] == "applied"
    assert c.post("api/fixes/e1", json={"decision": "reject", "content_sha256": sha}, headers=H).status_code == 409


# ---- applying (owner, role rocky) ---------------------------------------------------------

class Sinks:
    def __init__(self, fail_register=False):
        self.ingested, self.registered, self.fail_register = [], [], fail_register

    def ingest(self, text, source):
        self.ingested.append((text, source))

    def register(self, row):
        if self.fail_register:
            raise RuntimeError("db down")
        self.registered.append(row)


def _approve(tmp_path, correction=FIX["correction"], reviewer="owner"):
    ap = tmp_path / "approvals.jsonl"
    _write(ap, [{"exchange_id": "e1", "decision": "approve", "reviewer": reviewer, "via": "tailscale-login",
                 "at": "2026-11-25T12:00:00+00:00", "question": EX["question"], "correction": correction,
                 "content_sha256": _sha(FIX["correction"])}])
    return ap


def test_apply_ingests_notice_and_registers_its_exact_hash(tmp_path):
    ap, done, s = _approve(tmp_path), tmp_path / "applied.jsonl", Sinks()
    out = fixes.apply_approvals(ap, done, ingest=s.ingest, register=s.register, confirm=lambda n: True)
    [(text, source)] = s.ingested
    assert FIX["correction"] in text and EX["question"] in text and source == fixes.NOTICE_SOURCE
    [row] = s.registered
    assert row["content_sha256"] == _sha(text) and row["athena_source"] == fixes.NOTICE_SOURCE
    assert "e1" in row["evidence"] and row["approved_by"].startswith("rocky")
    assert [r["step"] for r in _read(done)] == ["ingested", "registered"]
    assert out == {"applied": 1, "skipped": 0, "refused": 0, "failed": 0}


def test_apply_is_idempotent(tmp_path):
    ap, done, s = _approve(tmp_path), tmp_path / "applied.jsonl", Sinks()
    fixes.apply_approvals(ap, done, ingest=s.ingest, register=s.register, confirm=lambda n: True)
    fixes.apply_approvals(ap, done, ingest=s.ingest, register=s.register, confirm=lambda n: True)
    assert len(s.ingested) == 1 and len(s.registered) == 1


def test_failed_register_resumes_without_reingesting(tmp_path):
    ap, done = _approve(tmp_path), tmp_path / "applied.jsonl"
    bad = Sinks(fail_register=True)
    out = fixes.apply_approvals(ap, done, ingest=bad.ingest, register=bad.register, confirm=lambda n: True)
    assert out["failed"] == 1 and [r["step"] for r in _read(done)] == ["ingested"]
    good = Sinks()
    fixes.apply_approvals(ap, done, ingest=good.ingest, register=good.register, confirm=lambda n: True)
    assert good.ingested == [] and len(good.registered) == 1


def test_apply_refuses_tampered_or_non_owner_approvals(tmp_path):
    for ap in (_approve(tmp_path, correction="tampered text"), _approve(tmp_path, reviewer="agent")):
        s = Sinks()
        out = fixes.apply_approvals(ap, tmp_path / "applied.jsonl", ingest=s.ingest, register=s.register,
                                    confirm=lambda n: True)
        assert s.ingested == [] and s.registered == [] and out["refused"] == 1


def test_apply_skips_what_the_owner_declines(tmp_path):
    ap, done, s = _approve(tmp_path), tmp_path / "applied.jsonl", Sinks()
    out = fixes.apply_approvals(ap, done, ingest=s.ingest, register=s.register, confirm=lambda n: False)
    assert s.ingested == [] and out["skipped"] == 1 and not done.exists()


def test_rejection_after_approval_is_not_applied(tmp_path):
    ap = _approve(tmp_path)
    rows = _read(ap)
    _write(ap, rows + [dict(rows[0], decision="reject", at="2026-11-25T13:00:00+00:00")])
    s = Sinks()
    fixes.apply_approvals(ap, tmp_path / "applied.jsonl", ingest=s.ingest, register=s.register,
                          confirm=lambda n: True)
    assert s.ingested == []


def test_register_sql_uses_psql_variables_not_string_building():
    argv, sql = fixes.register_command({"content_sha256": "a" * 64, "athena_source": "s", "approved_by": "rocky",
                                        "evidence": "x'); DROP TABLE t; --", "note": "n"})
    assert argv[:6] == ["podman", "exec", "-i", "amara-matrix", "psql", "-U"] and "rocky" in argv
    assert "DROP" not in sql and ":'evidence'" in sql and "ON_ERROR_STOP=1" in argv


def test_apply_script_fails_closed_without_ingest_key(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("apply_fixes", "scripts/athena_apply_fixes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with pytest.raises(RuntimeError):
        mod.ingest_key(env={}, env_file=tmp_path / "missing.env")
    assert mod.ingest_key(env={"ATHENA_API_KEY": "k"}, env_file=tmp_path / "missing.env") == "k"
