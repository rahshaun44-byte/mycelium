"""Athena Pocket: phone chat + training service (ai_training/pocket/pocket_server.py)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_training.pocket.pocket_server import PocketConfig, create_app

OWNER = "owner@github"


def _items():
    return [
        {"id": "ATH-001", "question": "Q one?", "expected_sources": ["a.md"], "expected_behavior": "answer",
         "kind": "lexical", "split": "test"},
        {"id": "ATH-002", "question": "Q two?", "expected_sources": [], "expected_behavior": "refuse",
         "kind": "unanswerable", "split": "dev"},
        {"id": "ATH-003", "question": "Q three?", "expected_sources": ["b.md"], "expected_behavior": "answer",
         "kind": "paraphrase", "split": "dev"},
    ]


@pytest.fixture
def env(tmp_path):
    eval_set = tmp_path / "v3.jsonl"
    eval_set.write_text("".join(json.dumps(i) + "\n" for i in _items()))
    review = tmp_path / "review.jsonl"
    # Agent batch: approve 001, flag 003. 002 untouched.
    review.write_text(
        json.dumps({"id": "ATH-001", "verdict": "approve", "note": "machine"}) + "\n"
        + json.dumps({"id": "ATH-003", "verdict": "flag", "note": "broad", "reviewer": "agent"}) + "\n"
    )
    calls = []

    def fake_athena(question: str):
        calls.append(question)
        return {"answer": f"answer to {question}", "sources": ["a.md"], "model": "athena:latest",
                "retrieval_status": "MATCHES_FOUND"}

    cfg = PocketConfig(eval_set=eval_set, review_file=review, feedback_file=tmp_path / "fb.jsonl",
                       owner_login=OWNER, owner_ips=("100.1.2.3",), snapshot=None, ask_athena=fake_athena,
                       training_status=tmp_path / "status.json", db_path=tmp_path / "pocket.db")
    return cfg, TestClient(create_app(cfg)), calls


def owner_headers():
    return {"Tailscale-User-Login": OWNER}


def test_index_is_served(env):
    _, client, _ = env
    r = client.get("/")
    assert r.status_code == 200
    assert "Athena" in r.text
    assert r.headers["content-security-policy"]


def test_ask_proxies_to_athena_and_logs_exchange(env):
    cfg, client, calls = env
    r = client.post("/api/ask", json={"question": "  What is QFXK?  "}, headers=owner_headers())
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "answer to What is QFXK?"
    assert body["sources"] == ["a.md"]
    assert body["exchange_id"]
    assert calls == ["What is QFXK?"]
    rows = [json.loads(l) for l in cfg.feedback_file.read_text().splitlines()]
    assert rows[0]["type"] == "exchange" and rows[0]["exchange_id"] == body["exchange_id"]
    assert oct(cfg.feedback_file.stat().st_mode & 0o777) == "0o600"


def test_ask_rejects_empty_and_oversized(env):
    _, client, _ = env
    assert client.post("/api/ask", json={"question": "   "}).status_code == 400
    assert client.post("/api/ask", json={"question": "x" * 2001}).status_code == 400


def test_ask_reports_athena_unavailable(env, tmp_path):
    cfg, _, _ = env

    def down(_q):
        raise OSError("connection refused")

    cfg2 = PocketConfig(**{**cfg.__dict__, "ask_athena": down})
    r = TestClient(create_app(cfg2)).post("/api/ask", json={"question": "hi"})
    assert r.status_code == 503
    assert "unavailable" in r.json()["detail"].lower()


def test_feedback_records_rating_and_correction_without_trusting_it(env):
    cfg, client, _ = env
    ex = client.post("/api/ask", json={"question": "q"}, headers=owner_headers()).json()["exchange_id"]
    r = client.post("/api/feedback", json={"exchange_id": ex, "rating": "down",
                                            "correction": "The real answer is 64."}, headers=owner_headers())
    assert r.status_code == 200
    rows = [json.loads(l) for l in cfg.feedback_file.read_text().splitlines()]
    fb = rows[-1]
    assert fb["type"] == "feedback" and fb["rating"] == "down"
    assert fb["correction"] == "The real answer is 64."
    assert fb["reviewer"] == "owner"
    assert fb["status"] == "proposed"  # a proposal, never a registered correction


def test_feedback_unknown_exchange_and_bad_rating(env):
    _, client, _ = env
    assert client.post("/api/feedback", json={"exchange_id": "nope", "rating": "up"}).status_code == 404
    ex = client.post("/api/ask", json={"question": "q"}).json()["exchange_id"]
    assert client.post("/api/feedback", json={"exchange_id": ex, "rating": "meh"}).status_code == 400


def test_review_queue_ignores_agent_verdicts_and_puts_agent_flags_first(env):
    _, client, _ = env
    r = client.get("/api/review/next", headers=owner_headers()).json()
    assert r["progress"] == {"owner_reviewed": 0, "total": 3}
    assert r["item"]["id"] == "ATH-003"  # agent-flagged first
    assert r["item"]["agent_verdict"] == {"verdict": "flag", "note": "broad"}


def test_skipped_cards_go_to_the_back(env):
    _, client, _ = env
    r = client.get("/api/review/next?skip=ATH-003", headers=owner_headers()).json()
    assert r["item"]["id"] == "ATH-001"
    r = client.get("/api/review/next?skip=ATH-001,ATH-002,ATH-003", headers=owner_headers()).json()
    assert r["item"]["id"] == "ATH-003"  # all skipped: original order returns, nothing lost


def test_owner_verdict_via_tailnet_is_recorded_as_owner(env):
    cfg, client, _ = env
    r = client.post("/api/review/ATH-003", json={"verdict": "approve"}, headers=owner_headers())
    assert r.status_code == 200 and r.json()["reviewer"] == "owner"
    last = json.loads(cfg.review_file.read_text().splitlines()[-1])
    assert last["id"] == "ATH-003" and last["reviewer"] == "owner" and last["verdict"] == "approve"
    nxt = client.get("/api/review/next", headers=owner_headers()).json()
    assert nxt["progress"]["owner_reviewed"] == 1
    assert nxt["item"]["id"] != "ATH-003"


def test_verdict_without_owner_login_is_refused(env):
    cfg, client, _ = env
    before = cfg.review_file.read_text()
    assert client.post("/api/review/ATH-001", json={"verdict": "approve"}).status_code == 403
    r = client.post("/api/review/ATH-001", json={"verdict": "approve"},
                    headers={"Tailscale-User-Login": "someone@else"})
    assert r.status_code == 403
    assert cfg.review_file.read_text() == before


def test_verdict_validation(env):
    _, client, _ = env
    assert client.post("/api/review/ATH-999", json={"verdict": "approve"}, headers=owner_headers()).status_code == 404
    assert client.post("/api/review/ATH-001", json={"verdict": "maybe"}, headers=owner_headers()).status_code == 400


def test_queue_done_when_all_owner_reviewed(env):
    _, client, _ = env
    for qid in ("ATH-001", "ATH-002", "ATH-003"):
        client.post("/api/review/" + qid, json={"verdict": "approve"}, headers=owner_headers())
    r = client.get("/api/review/next", headers=owner_headers()).json()
    assert r["item"] is None and r["progress"] == {"owner_reviewed": 3, "total": 3}


def test_me_reports_owner_status(env):
    _, client, _ = env
    assert client.get("/api/me", headers=owner_headers()).json()["owner"] is True
    assert client.get("/api/me").json()["owner"] is False


def test_owner_device_ip_counts_when_login_header_absent(env):
    cfg, client, _ = env
    h = {"X-Forwarded-For": "100.1.2.3"}
    assert client.get("/api/me", headers=h).json()["owner"] is True
    assert client.post("/api/review/ATH-002", json={"verdict": "flag"}, headers=h).status_code == 200
    assert client.get("/api/me", headers={"X-Forwarded-For": "100.9.9.9"}).json()["owner"] is False
    assert client.post("/api/review/ATH-002", json={"verdict": "flag"},
                       headers={"X-Forwarded-For": "100.9.9.9"}).status_code == 403


def test_training_status_counts_owner_judgements_and_shows_last_cycle(env):
    cfg, client, _ = env
    e1 = client.post("/api/ask", json={"question": "a"}, headers=owner_headers()).json()["exchange_id"]
    e2 = client.post("/api/ask", json={"question": "b"}, headers=owner_headers()).json()["exchange_id"]
    e3 = client.post("/api/ask", json={"question": "c"}).json()["exchange_id"]
    client.post("/api/feedback", json={"exchange_id": e1, "rating": "up"}, headers=owner_headers())
    client.post("/api/feedback", json={"exchange_id": e2, "rating": "down", "correction": "fix"}, headers=owner_headers())
    client.post("/api/feedback", json={"exchange_id": e3, "rating": "up"})  # not the owner: not counted
    client.post("/api/review/ATH-001", json={"verdict": "approve"}, headers=owner_headers())
    r = client.get("/api/training/status").json()
    assert r["ratings"] == {"up": 1, "down": 0, "fixes": 1} and r["verdicts"] == 1
    assert r["last_cycle"] is None
    cfg.training_status.write_text(json.dumps({"ran_at": "2026-11-26T09:00:00+00:00", "ok": True,
                                               "scores": {"eval_v4": {"hit@1": 0.7}}, "harvest": {"phone_eval": 1}}))
    r = client.get("/api/training/status").json()
    assert r["last_cycle"]["ok"] is True and r["last_cycle"]["scores"]["eval_v4"]["hit@1"] == 0.7
