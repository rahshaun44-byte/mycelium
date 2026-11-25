"""Athena Pocket v2: threads that follow you, streaming chat, one-tap actions (owner only)."""
import json

import pytest
from fastapi.testclient import TestClient

from ai_training.pocket.actions import Actions
from ai_training.pocket.pocket_server import PocketConfig, create_app
from ai_training.pocket.threads import ThreadStore

OWNER = "owner@github"
H = {"Tailscale-User-Login": OWNER}


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, timeout=60):
        self.calls.append(list(argv))
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            return 0, "\n".join("active" for _ in argv[3:])
        if argv[:3] == ["systemctl", "--user", "--failed"]:
            return 0, ""
        return 0, "ok"


@pytest.fixture
def env(tmp_path):
    seen = {}

    def athena_stream(question):
        seen["athena"] = question
        yield {"type": "meta", "sources": ["sentinel/QFXK.md"], "model": "athena:latest"}
        for t in ["The ", "answer ", "is 64."]:
            yield {"type": "token", "text": t}
        yield {"type": "done", "timings_ms": {"total": 900}}

    def quick_stream(messages):
        seen["quick"] = messages
        yield {"type": "meta", "sources": [], "model": "qwen3"}
        yield {"type": "token", "text": "Quick reply."}
        yield {"type": "done", "timings_ms": {"total": 300}}

    runner = FakeRunner()
    cfg = PocketConfig(eval_set=tmp_path / "v3.jsonl", review_file=tmp_path / "r.jsonl",
                       feedback_file=tmp_path / "fb.jsonl", training_status=tmp_path / "st.json",
                       owner_login=OWNER, owner_ips=(), snapshot=None,
                       ask_athena=lambda q: {"answer": "a", "sources": []},
                       db_path=tmp_path / "pocket.db", athena_stream=athena_stream, quick_stream=quick_stream,
                       actions=Actions(run=runner, log_file=tmp_path / "actions.jsonl", status_probe=lambda: []))
    (tmp_path / "v3.jsonl").write_text("")
    return cfg, TestClient(create_app(cfg)), seen, runner


def _events(resp):
    return [json.loads(l) for l in resp.text.splitlines() if l.strip()]


# ---- threads ------------------------------------------------------------------------------

def test_thread_store_roundtrip(tmp_path):
    ts = ThreadStore(tmp_path / "t.db")
    tid = ts.create("athena")
    ts.add_message(tid, "user", "What is QFXK?", mode="athena")
    ts.add_message(tid, "assistant", "A wire format.", mode="athena", sources=["a.md"], exchange_id="e1")
    t = ts.get(tid)
    assert t["thread"]["title"] == "What is QFXK?"
    assert [m["role"] for m in t["messages"]] == ["user", "assistant"]
    assert t["messages"][1]["sources"] == ["a.md"] and t["messages"][1]["exchange_id"] == "e1"
    assert ts.list()[0]["id"] == tid
    assert oct((tmp_path / "t.db").stat().st_mode & 0o777) == "0o600"


def test_chat_stream_athena_creates_thread_persists_and_logs_exchange(env):
    cfg, client, seen, _ = env
    r = client.post("/api/chat/stream", json={"text": "How many sessions?", "mode": "athena"}, headers=H)
    assert r.status_code == 200
    ev = _events(r)
    assert ev[0]["type"] == "thread"
    tid = ev[0]["id"]
    assert "".join(e["text"] for e in ev if e["type"] == "token") == "The answer is 64."
    done = [e for e in ev if e["type"] == "done"][0]
    assert done["exchange_id"] and done["message_id"]
    assert seen["athena"] == "How many sessions?"
    t = client.get(f"/api/threads/{tid}", headers=H).json()
    assert [m["role"] for m in t["messages"]] == ["user", "assistant"]
    assert t["messages"][1]["text"] == "The answer is 64."
    ex = [json.loads(l) for l in cfg.feedback_file.read_text().splitlines()]
    assert ex[-1]["type"] == "exchange" and ex[-1]["exchange_id"] == done["exchange_id"]
    assert ex[-1]["sources"] == ["sentinel/QFXK.md"] and ex[-1]["mode"] == "athena"


def test_quick_mode_sends_thread_history(env):
    _, client, seen, _ = env
    ev = _events(client.post("/api/chat/stream", json={"text": "first", "mode": "quick"}, headers=H))
    tid = ev[0]["id"]
    client.post("/api/chat/stream", json={"thread_id": tid, "text": "second", "mode": "quick"}, headers=H)
    roles = [(m["role"], m["content"]) for m in seen["quick"] if m["role"] != "system"]
    assert roles == [("user", "first"), ("assistant", "Quick reply."), ("user", "second")]
    assert seen["quick"][0]["role"] == "system"


def test_stream_error_is_reported_and_partial_answer_kept(env):
    cfg, _, _, _ = env

    def broken(_q):
        yield {"type": "meta", "sources": []}
        yield {"type": "token", "text": "partial"}
        raise OSError("ollama went away")

    cfg2 = PocketConfig(**{**cfg.__dict__, "athena_stream": broken})
    c = TestClient(create_app(cfg2))
    ev = _events(c.post("/api/chat/stream", json={"text": "q", "mode": "athena"}, headers=H))
    assert ev[-1]["type"] == "error" and "ollama went away" in ev[-1]["error"]
    tid = ev[0]["id"]
    msgs = c.get(f"/api/threads/{tid}", headers=H).json()["messages"]
    assert msgs[-1]["text"] == "partial" and msgs[-1]["error"]


def test_chat_validation(env):
    _, client, _, _ = env
    assert client.post("/api/chat/stream", json={"text": " ", "mode": "athena"}, headers=H).status_code == 400
    assert client.post("/api/chat/stream", json={"text": "x", "mode": "nope"}, headers=H).status_code == 400
    assert client.post("/api/chat/stream", json={"text": "x", "thread_id": "missing"}, headers=H).status_code == 404


def test_threads_are_owner_only(env):
    _, client, _, _ = env
    assert client.get("/api/threads").status_code == 403
    assert client.post("/api/chat/stream", json={"text": "hi"}).status_code == 403
    assert client.get("/api/threads", headers=H).status_code == 200


def test_delete_thread(env):
    _, client, _, _ = env
    tid = _events(client.post("/api/chat/stream", json={"text": "hi"}, headers=H))[0]["id"]
    assert client.delete(f"/api/threads/{tid}", headers=H).status_code == 200
    assert client.get(f"/api/threads/{tid}", headers=H).status_code == 404


# ---- actions ------------------------------------------------------------------------------

def test_actions_list_and_owner_only(env):
    _, client, _, _ = env
    assert client.get("/api/actions").status_code == 403
    a = client.get("/api/actions", headers=H).json()
    ids = {x["id"] for x in a["actions"]}
    assert {"health", "restart", "training"} <= ids
    targets = {s["unit"] for s in a["services"]}
    assert "athena-node" in targets
    assert not targets & {"quantum-flex-engine-mycelium", "amara-matrix", "opa-immune", "athena-pocket"}


def test_restart_allowlisted_service(env):
    cfg, client, _, runner = env
    r = client.post("/api/actions/restart", json={"target": "athena-node"}, headers=H)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert ["systemctl", "--user", "restart", "--no-block", "athena-node.service"] in runner.calls
    log = [json.loads(l) for l in (cfg.actions.log_file).read_text().splitlines()]
    assert log[-1]["action"] == "restart" and log[-1]["target"] == "athena-node"


@pytest.mark.parametrize("target", ["quantum-flex-engine-mycelium", "amara-matrix", "opa-immune",
                                    "athena-pocket", "sshd", "athena-node; rm -rf ~"])
def test_restart_refuses_anything_off_the_list(env, target):
    _, client, _, runner = env
    r = client.post("/api/actions/restart", json={"target": target}, headers=H)
    assert r.status_code == 400
    assert not any("restart" in c for c in runner.calls)


def test_actions_refused_without_owner(env):
    _, client, _, runner = env
    assert client.post("/api/actions/restart", json={"target": "athena-node"}).status_code == 403
    assert client.post("/api/actions/training", json={}).status_code == 403
    assert runner.calls == []


def test_training_action_starts_unit_without_blocking(env):
    _, client, _, runner = env
    assert client.post("/api/actions/training", json={}, headers=H).json()["ok"] is True
    assert ["systemctl", "--user", "start", "--no-block", "athena-training-cycle.service"] in runner.calls


def test_health_action_reports_checks(env):
    cfg, _, _, _ = env
    cfg2 = PocketConfig(**{**cfg.__dict__, "actions": Actions(
        run=FakeRunner(), log_file=cfg.actions.log_file,
        status_probe=lambda: [{"name": "Engine", "ok": True, "detail": "ACTIVE"},
                              {"name": "Seal", "ok": False, "detail": "mismatch"}])})
    r = TestClient(create_app(cfg2)).post("/api/actions/health", json={}, headers=H).json()
    assert r["ok"] is False
    names = [c["name"] for c in r["checks"]]
    assert "Engine" in names and "Seal" in names and "Services" in names
