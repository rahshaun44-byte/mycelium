#!/usr/bin/env python3
"""Athena Pocket: talk to Athena and train her from the phone.

Loopback service (default 127.0.0.1:8766), reached from the Pixel through `tailscale serve`
under /pocket on the existing tailnet HTTPS name. Two jobs:

  Ask    POST /api/ask       question -> Athena /query (127.0.0.1:8001), exchange logged
         POST /api/feedback  thumbs up/down and an optional correction for an exchange
  Train  GET  /api/review/next      next eval question the owner has not judged yet
         POST /api/review/{qid}     owner verdict -> eval_set_v3.owner_review.jsonl
  Chat   POST /api/chat/stream      streaming answer (NDJSON) in a saved thread; mode athena|quick
         GET/DELETE /api/threads... conversations stored on the Yoga, shared by Pixel and Yoga
  Do     GET  /api/actions, POST /api/actions/{health|restart|training}  (owner taps; allowlist)
  Fixes  GET  /api/fixes, POST /api/fixes/{exchange_id}  owner approves/rejects a ✏️ fix -> 0600 queue;
         the owner applies approved ones as rocky with scripts/athena_apply_fixes.py

Trust rules:
- A verdict is written only when the request comes from the owner: Tailscale-User-Login equal
  to the owner login (tailscale serve sets it for user-owned devices), or a forwarded client
  address in the owner's device list (the Pixel's tailnet IPs), for when the login header is
  absent (tagged devices get none). Anything else gets 403, so an
  agent on this host cannot add owner verdicts through this service by accident. A same-user
  process could still forge the header on loopback; that is not a trust boundary and is not
  claimed to be one.
- Feedback and corrections are stored as proposals (0600 JSONL outside the repo). Nothing here
  writes to Athena's store or to athena_correction_registry; promotion stays with the AI lab.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from ai_training.pocket import fixes, streams
from ai_training.pocket.actions import Actions
from ai_training.pocket.threads import ThreadStore

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
EVAL_DIR = HERE.parent / "evaluation" / "athena_retrieval"
DEFAULT_FEEDBACK = Path.home() / ".local/state/quantum-flex-mycelium/athena_pocket_feedback.jsonl"
DEFAULT_DB = Path.home() / ".local/state/quantum-flex-mycelium/athena_pocket.db"
MODES = {"athena", "quick"}

MAX_QUESTION = 2000
MAX_TEXT = 4000
VERDICTS = {"approve", "flag", "wrong_behavior"}
RATINGS = {"up", "down"}

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _athena_http(question: str, url: str = "http://127.0.0.1:8001/query", timeout: float = 150.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps({"question": question}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _latest_snapshot() -> Optional[Path]:
    snaps = sorted((Path.home() / "qf-private/athena-eval-snapshots").glob("athena_vectors-*.db"))
    return snaps[-1] if snaps else None


def _source_previews(sources: List[str], snapshot: Optional[Path]) -> Dict[str, str]:
    if not snapshot or not sources:
        return {}
    from ai_training.evaluation.athena_retrieval.review_server import fetch_source_previews
    return fetch_source_previews(sources, snapshot)


SOCIAL_EVAL = HERE.parent / "evaluation" / "athena_social" / "social_eval_v1.jsonl"


@dataclass
class PocketConfig:
    eval_set: Path = EVAL_DIR / "eval_set_v3.jsonl"
    extra_eval_sets: Optional[tuple] = None
    review_file: Path = EVAL_DIR / "eval_set_v3.owner_review.jsonl"
    feedback_file: Path = DEFAULT_FEEDBACK
    training_status: Path = Path.home() / "qf-private/athena-training/status.json"
    owner_login: str = field(default_factory=lambda: os.environ.get("QF_POCKET_OWNER_LOGIN", "rahshaun44-byte@github"))
    owner_ips: tuple = field(default_factory=lambda: tuple(
        ip.strip() for ip in os.environ.get("QF_POCKET_OWNER_IPS", "100.108.225.93,fd7a:115c:a1e0::6a2e:e15e").split(",")
        if ip.strip()))
    snapshot: Optional[Path] = field(default_factory=_latest_snapshot)
    ask_athena: Callable[[str], Dict[str, Any]] = _athena_http
    db_path: Path = DEFAULT_DB
    athena_stream: Callable[[str], Any] = streams.athena_stream
    quick_stream: Callable[[List[Dict[str, str]]], Any] = streams.quick_stream
    actions: Actions = field(default_factory=Actions)
    approvals_file: Path = fixes.DEFAULT_APPROVALS
    applied_file: Path = fixes.DEFAULT_APPLIED


class FixDecision(BaseModel):
    decision: str
    content_sha256: str


class AskRequest(BaseModel):
    question: str


class FeedbackRequest(BaseModel):
    exchange_id: str
    rating: str
    correction: Optional[str] = None


class ChatRequest(BaseModel):
    text: str
    mode: Optional[str] = "athena"
    thread_id: Optional[str] = None


class ActionRequest(BaseModel):
    target: Optional[str] = None


class VerdictRequest(BaseModel):
    verdict: str
    note: Optional[str] = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn line never blocks the rest of the log
    return rows


def _append_private(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def create_app(cfg: Optional[PocketConfig] = None) -> FastAPI:
    cfg = cfg or PocketConfig()
    lock = threading.Lock()
    app = FastAPI(title="Athena Pocket", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def owner_via(request: Request) -> Optional[str]:
        if cfg.owner_login and request.headers.get("tailscale-user-login", "") == cfg.owner_login:
            return "tailscale-login"
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if fwd and fwd in cfg.owner_ips:
            return "owner-device-ip"
        return None

    def is_owner(request: Request) -> bool:
        return owner_via(request) is not None

    def require_owner(request: Request) -> None:
        if not is_owner(request):
            raise HTTPException(403, "Open Pocket through your tailnet link (https://…ts.net/pocket/) to use this")

    threads = ThreadStore(cfg.db_path)

    # ---- page -------------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))

    @app.get("/{name}")
    def static_file(name: str):
        allowed = {"pocket.js": "text/javascript", "manifest.webmanifest": "application/manifest+json",
                   "icon.svg": "image/svg+xml"}
        if name not in allowed:
            raise HTTPException(404)
        return FileResponse(STATIC / name, media_type=allowed[name])

    @app.get("/api/me")
    def me(request: Request):
        via = owner_via(request)
        # Identity trace (header names and identity values only), to confirm what serve sends.
        print(json.dumps({"pocket_me": _now(), "owner_via": via,
                          "login": request.headers.get("tailscale-user-login"),
                          "xff": request.headers.get("x-forwarded-for"),
                          "headers": sorted(h for h in request.headers.keys())}), flush=True)
        return {"owner": via is not None, "quick_model": streams.QUICK_MODEL}

    # ---- chat (streaming, threads) ----------------------------------------------------
    @app.get("/api/threads")
    def list_threads(request: Request):
        require_owner(request)
        return {"threads": threads.list()}

    @app.get("/api/threads/{tid}")
    def get_thread(tid: str, request: Request):
        require_owner(request)
        t = threads.get(tid)
        if t is None:
            raise HTTPException(404, "No such conversation")
        return t

    @app.delete("/api/threads/{tid}")
    def delete_thread(tid: str, request: Request):
        require_owner(request)
        if not threads.delete(tid):
            raise HTTPException(404, "No such conversation")
        return {"ok": True}

    @app.post("/api/chat/stream")
    def chat_stream(req: ChatRequest, request: Request):
        require_owner(request)
        text, mode = req.text.strip(), (req.mode or "athena")
        if not text or len(text) > MAX_QUESTION:
            raise HTTPException(400, f"Message must be 1-{MAX_QUESTION} characters")
        if mode not in MODES:
            raise HTTPException(400, f"mode must be one of {sorted(MODES)}")
        if req.thread_id:
            if not threads.exists(req.thread_id):
                raise HTTPException(404, "No such conversation")
            tid = req.thread_id
        else:
            tid = threads.create(mode)
        threads.add_message(tid, "user", text, mode=mode)
        quick_messages = [{"role": "system", "content": streams.QUICK_SYSTEM}] + threads.history(tid)

        def events():
            yield json.dumps({"type": "thread", "id": tid}) + "\n"
            parts: List[str] = []
            meta: Dict[str, Any] = {}
            done: Dict[str, Any] = {}
            err: Optional[str] = None
            try:
                source = cfg.athena_stream(text) if mode == "athena" else cfg.quick_stream(quick_messages)
                for ev in source:
                    kind = ev.get("type")
                    if kind == "meta":
                        meta = ev
                        yield json.dumps(ev) + "\n"
                    elif kind == "token":
                        parts.append(ev.get("text", ""))
                        yield json.dumps({"type": "token", "text": ev.get("text", "")}) + "\n"
                    elif kind == "done":
                        done = ev
            except Exception as e:  # noqa: BLE001 - sent to the phone and stored with the message
                err = f"{type(e).__name__}: {e}"
            answer = "".join(parts).strip()
            sources = [str(x) for x in (meta.get("sources") or [])]
            ex_id = uuid.uuid4().hex[:16] if answer and not err else None
            mid = threads.add_message(tid, "assistant", answer, mode=mode, model=meta.get("model"),
                                      sources=sources, exchange_id=ex_id, error=err)
            if ex_id:
                with lock:
                    _append_private(cfg.feedback_file, {
                        "type": "exchange", "exchange_id": ex_id, "at": _now(), "question": text,
                        "answer": answer, "sources": sources, "model": meta.get("model"), "mode": mode,
                        "thread_id": tid, "owner": True})
            if err:
                yield json.dumps({"type": "error", "error": err, "message_id": mid}) + "\n"
            else:
                yield json.dumps({"type": "done", "message_id": mid, "exchange_id": ex_id,
                                  "timings_ms": done.get("timings_ms", {})}) + "\n"

        return StreamingResponse(events(), media_type="application/x-ndjson",
                                 headers={"X-Accel-Buffering": "no"})

    # ---- do (one-tap actions) ----------------------------------------------------------
    @app.get("/api/actions")
    def list_actions(request: Request):
        require_owner(request)
        return cfg.actions.catalog()

    @app.post("/api/actions/{action}")
    def run_action(action: str, req: ActionRequest, request: Request):
        require_owner(request)
        try:
            if action == "health":
                return cfg.actions.health()
            if action == "restart":
                return cfg.actions.restart(req.target)
            if action == "training":
                return cfg.actions.training()
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        raise HTTPException(404, "Unknown action")

    # ---- ask --------------------------------------------------------------------------
    @app.post("/api/ask")
    def ask(req: AskRequest, request: Request):
        q = req.question.strip()
        if not q or len(q) > MAX_QUESTION:
            raise HTTPException(400, f"Question must be 1-{MAX_QUESTION} characters")
        try:
            res = cfg.ask_athena(q)
        except Exception as e:  # noqa: BLE001 - reported to the caller, not swallowed
            raise HTTPException(503, f"Athena unavailable: {type(e).__name__}") from e
        ex_id = uuid.uuid4().hex[:16]
        answer = str(res.get("answer", ""))
        sources = [str(s) for s in (res.get("sources") or [])]
        with lock:
            _append_private(cfg.feedback_file, {
                "type": "exchange", "exchange_id": ex_id, "at": _now(), "question": q, "answer": answer,
                "sources": sources, "model": res.get("model"), "retrieval_status": res.get("retrieval_status"),
                "owner": is_owner(request),
            })
        return {"exchange_id": ex_id, "answer": answer, "sources": sources, "model": res.get("model"),
                "retrieval_status": res.get("retrieval_status")}

    @app.post("/api/feedback")
    def feedback(req: FeedbackRequest, request: Request):
        if req.rating not in RATINGS:
            raise HTTPException(400, "rating must be up or down")
        correction = (req.correction or "").strip()
        if len(correction) > MAX_TEXT:
            raise HTTPException(400, f"Correction must be under {MAX_TEXT} characters")
        with lock:
            known = any(r.get("type") == "exchange" and r.get("exchange_id") == req.exchange_id
                        for r in _read_jsonl(cfg.feedback_file))
            if not known:
                raise HTTPException(404, "Unknown exchange")
            row = {"type": "feedback", "exchange_id": req.exchange_id, "at": _now(), "rating": req.rating,
                   "reviewer": "owner" if is_owner(request) else "unattributed", "status": "proposed"}
            if correction:
                row["correction"] = correction
            _append_private(cfg.feedback_file, row)
        return {"ok": True}

    @app.get("/api/training/status")
    def training_status():
        """What the owner's judgements have become: counts now, and the last daily cycle."""
        rows = _read_jsonl(cfg.feedback_file)
        latest: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            if r.get("type") == "feedback" and r.get("reviewer") == "owner":
                latest[r["exchange_id"]] = r
        ratings = {"up": sum(1 for r in latest.values() if r.get("rating") == "up"),
                   "down": sum(1 for r in latest.values() if r.get("rating") == "down" and not r.get("correction")),
                   "fixes": sum(1 for r in latest.values() if r.get("correction"))}
        owner, _agent = verdict_state()
        last = None
        if cfg.training_status.is_file():
            try:
                s = json.loads(cfg.training_status.read_text(encoding="utf-8"))
                last = {"ran_at": s.get("ran_at"), "ok": s.get("ok"), "error": s.get("error"),
                        "scores": s.get("scores"), "harvest": s.get("harvest")}
            except (OSError, json.JSONDecodeError) as e:
                last = {"ok": False, "error": f"status unreadable: {type(e).__name__}"}
        return {"ratings": ratings, "verdicts": len(owner), "last_cycle": last}

    # ---- fixes (owner approves; the owner applies as rocky, outside this service) --------
    def current_fixes() -> List[Dict[str, Any]]:
        return fixes.list_fixes(_read_jsonl(cfg.feedback_file), fixes.read_jsonl(cfg.approvals_file),
                                fixes.read_jsonl(cfg.applied_file))

    @app.get("/api/fixes")
    def list_fixes(request: Request):
        require_owner(request)
        return {"fixes": current_fixes()}

    @app.post("/api/fixes/{exchange_id}")
    def decide_fix(exchange_id: str, req: FixDecision, request: Request):
        require_owner(request)
        if req.decision not in fixes.DECISIONS:
            raise HTTPException(400, f"decision must be one of {sorted(fixes.DECISIONS)}")
        with lock:
            fix = next((f for f in current_fixes() if f["exchange_id"] == exchange_id), None)
            if fix is None:
                raise HTTPException(404, "No fix for that exchange")
            if fix["state"] == "applied":
                raise HTTPException(409, "Already applied to Athena; the registry cannot be changed")
            if req.content_sha256 != fix["content_sha256"]:
                raise HTTPException(409, "This fix was edited since you loaded it; reload and decide again")
            fixes.append_private(cfg.approvals_file, fixes.decision_row(fix, req.decision, owner_via(request)))
        return {"ok": True, "state": "approved" if req.decision == "approve" else "rejected"}

    # ---- train ------------------------------------------------------------------------
    def load_items() -> List[Dict[str, Any]]:
        items = _read_jsonl(cfg.eval_set)
        extras = cfg.extra_eval_sets
        if extras is None and cfg.eval_set == EVAL_DIR / "eval_set_v3.jsonl" and SOCIAL_EVAL.is_file():
            extras = (SOCIAL_EVAL,)
        for extra_path in (extras or ()):
            items.extend(_read_jsonl(Path(extra_path)))
        return items

    def verdict_state():
        owner, agent = {}, {}
        for r in _read_jsonl(cfg.review_file):
            qid = r.get("id")
            if not qid:
                continue
            if r.get("reviewer") == "owner":
                owner[qid] = r
            else:
                agent[qid] = r
        return owner, agent

    @app.get("/api/review/next")
    def review_next(skip: str = ""):
        items = load_items()
        owner, agent = verdict_state()
        skipped = {s for s in skip.split(",") if s}
        pending = [i for i in items if i["id"] not in owner]
        # Skipped cards go to the back of the queue, not out of it.
        pending.sort(key=lambda i: (i["id"] in skipped, 0 if agent.get(i["id"], {}).get("verdict") == "flag" else 1))
        progress = {"owner_reviewed": sum(1 for i in items if i["id"] in owner), "total": len(items)}
        if not pending:
            return {"item": None, "progress": progress}
        it = pending[0]
        a = agent.get(it["id"])
        previews = _source_previews(it.get("expected_sources", []), cfg.snapshot)
        if not previews and it.get("ideal_guidance"):
            previews = {f"guidance ({it.get('category', 'social')})": it["ideal_guidance"]}
        return {"progress": progress, "item": {
            "id": it["id"], "question": it.get("question"), "expected_sources": it.get("expected_sources", []),
            "expected_behavior": it.get("expected_behavior", "answer"), "kind": it.get("kind") or it.get("category"),
            "agent_verdict": {"verdict": a.get("verdict"), "note": a.get("note", "")} if a else None,
            "previews": previews,
        }}

    @app.post("/api/review/{qid}")
    def review_verdict(qid: str, req: VerdictRequest, request: Request):
        if not is_owner(request):
            raise HTTPException(403, "Verdicts are accepted only from the owner over the tailnet")
        if req.verdict not in VERDICTS:
            raise HTTPException(400, f"verdict must be one of {sorted(VERDICTS)}")
        if not any(i["id"] == qid for i in load_items()):
            raise HTTPException(404, "Unknown question")
        note = (req.note or "").strip()[:MAX_TEXT]
        entry = {"id": qid, "verdict": req.verdict, "note": note, "edited_fields": {}, "reviewed_at": _now(),
                 "reviewer": "owner", "via": "athena-pocket"}
        with lock:
            cfg.review_file.parent.mkdir(parents=True, exist_ok=True)
            with cfg.review_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return {"ok": True, "reviewer": "owner"}

    @app.exception_handler(HTTPException)
    async def _http_err(_request: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("QF_POCKET_PORT", "8766")))
