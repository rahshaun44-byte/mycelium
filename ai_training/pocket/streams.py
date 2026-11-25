"""Streaming answer sources for Athena Pocket. Each yields event dicts:
{"type": "meta", "sources": [...], "model": ...}, {"type": "token", "text": ...}, {"type": "done", ...}.
Errors are raised, not yielded; the server turns them into an in-band error event."""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Dict, Iterator, List

ATHENA_URL = os.environ.get("QF_POCKET_ATHENA_URL", "http://127.0.0.1:8001/query")
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
QUICK_MODEL = os.environ.get("QF_POCKET_QUICK_MODEL", "qf-qwen3-4b-instruct-16k:latest")

QUICK_SYSTEM = (
    "You are Quick, Rocky's fast assistant inside QuantumFlex, his self-hosted security system "
    "(Yoga laptop, Pixel phone, g6pro Kafka node). Rocky owns everything here. Be concise and practical; "
    "use short paragraphs, bullet lists and code blocks when useful. You cannot run commands, restart "
    "services or change anything: say which button in the Do tab, or which command, would do it, and "
    "let Rocky decide. If you do not know a current value, say so; never invent system state. "
    "For questions about QuantumFlex documents, suggest switching to Athena mode, which cites sources."
)


def athena_stream(question: str) -> Iterator[Dict[str, Any]]:
    req = urllib.request.Request(ATHENA_URL, data=json.dumps({"question": question, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        if "ndjson" not in resp.headers.get("Content-Type", ""):
            # Athena returned a plain answer (unindexed store, no matches): present it as one chunk.
            body = json.loads(resp.read().decode())
            yield {"type": "meta", "sources": body.get("sources", []), "model": body.get("model"),
                   "retrieval_status": body.get("retrieval_status")}
            yield {"type": "token", "text": body.get("answer", "")}
            yield {"type": "done", "timings_ms": body.get("timings_ms", {})}
            return
        for raw in resp:
            if raw.strip():
                ev = json.loads(raw)
                if ev.get("type") == "error":
                    raise RuntimeError(ev.get("error", "Athena stream error"))
                yield ev


def quick_stream(messages: List[Dict[str, str]]) -> Iterator[Dict[str, Any]]:
    payload = {"model": QUICK_MODEL, "messages": messages, "stream": True, "keep_alive": "30m",
               "options": {"temperature": 0.4, "num_ctx": 8192, "num_predict": 768}}
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    yield {"type": "meta", "sources": [], "model": QUICK_MODEL}
    with urllib.request.urlopen(req, timeout=180) as resp:
        for raw in resp:
            if not raw.strip():
                continue
            chunk = json.loads(raw)
            if chunk.get("error"):
                raise RuntimeError(chunk["error"])
            text = (chunk.get("message") or {}).get("content", "")
            if text:
                yield {"type": "token", "text": text}
            if chunk.get("done"):
                yield {"type": "done", "timings_ms": {
                    "total": round(chunk.get("total_duration", 0) / 1e6),
                    "ollama_load": round(chunk.get("load_duration", 0) / 1e6),
                    "ollama_prompt_eval": round(chunk.get("prompt_eval_duration", 0) / 1e6)}}
