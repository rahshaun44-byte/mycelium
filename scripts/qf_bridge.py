#!/usr/bin/env python3
"""Unified local LLM bridge for qfx-yoga: Athena RAG + Ollama chat + OpenCode CLI."""

import argparse
import json
import os
import readline
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

OLLAMA_URL = os.environ.get("QF_OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
ATHENA_URL = os.environ.get("QF_ATHENA_URL", "http://127.0.0.1:8001/query")
DEFAULT_MODEL = os.environ.get("QF_LOCAL_MODEL", "qf-qwen3-4b-instruct-16k:latest")
MAX_HISTORY_TURNS = 8

SYSTEM_PROMPT = (
    "You are a direct, practical local engineering assistant on qfx-yoga. "
    "Answer concisely with concrete facts, commands, or code. "
    "Never output generic AI disclaimers or claim you cannot help; if a task requires "
    "reading/editing files or running shell commands, tell the user to run /do <task> "
    "or give the exact command. Cite Athena sources only when provided in context."
)

REFUSAL_MARKERS = (
    "not capable of executing any actions",
    "as an ai developed by quantumflex",
)


def query_athena(question: str, top_k: int = 3) -> tuple[str, list[str]]:
    payload = json.dumps({"question": question, "top_k": top_k, "mode": "tactical"}).encode()
    req = urllib.request.Request(
        ATHENA_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        answer = str(data.get("answer", "")).strip()
        if any(m in answer.lower() for m in REFUSAL_MARKERS):
            answer = ""
        sources = [str(s) for s in data.get("sources", []) if s]
        chunks = [str(c) for c in [data.get("context", "")] if c]
        return ("\n".join(chunks[:3]).strip() or answer), sources
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return "", []


def chat_ollama(model: str, messages: list[dict[str, str]]) -> str:
    payload = json.dumps({"model": model, "messages": messages, "stream": False}).encode()
    req = urllib.request.Request(
        OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data.get("message", {}).get("content", "")).strip()


def run_opencode(task: str) -> int:
    if not shutil.which("opencode"):
        print("[error] 'opencode' binary not found in PATH.", file=sys.stderr)
        return 1
    print(f"[opencode -> {task}]")
    return subprocess.run(["opencode", "run", task], check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified local LLM bridge.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--no-athena", action="store_true")
    parser.add_argument("--do", dest="do_task")
    args = parser.parse_args()
    if args.do_task:
        return run_opencode(args.do_task)

    model, use_athena = args.model, not args.no_athena
    history: list[dict[str, str]] = []
    print(f"qf-bridge | model={model} | athena={'on' if use_athena else 'off'}")
    print("Commands: /do <task> (run OpenCode) | /athena | /model <name> | /clear | /quit\n")

    while True:
        try:
            user_input = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user_input:
            continue
        if user_input in ("/quit", "/exit", "exit", "quit"):
            break
        if user_input == "/clear":
            history.clear()
            print("[history cleared]")
            continue
        if user_input == "/athena":
            use_athena = not use_athena
            print(f"[athena={'on' if use_athena else 'off'}]")
            continue
        if user_input.startswith("/model "):
            model = user_input.split(" ", 1)[1].strip() or model
            print(f"[model={model}]")
            continue
        if user_input.startswith("/do "):
            task = user_input[4:].strip()
            if task:
                run_opencode(task)
            continue

        rag_note = ""
        if use_athena:
            rag_context, sources = query_athena(user_input)
            if rag_context:
                src_str = ", ".join(sources[:3]) if sources else "local index"
                rag_note = f"\n\n[Athena RAG context ({src_str})]:\n{rag_context}"
            elif sources:
                rag_note = f"\n\n[Athena sources]: {', '.join(sources[:3])}"

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *history[-(MAX_HISTORY_TURNS * 2) :],
            {"role": "user", "content": f"{user_input}{rag_note}"},
        ]
        try:
            reply = chat_ollama(model, messages)
        except Exception as exc:
            print(f"[ollama error: {exc}]", file=sys.stderr)
            continue

        print(f"\nlocal> {reply}\n")
        history.append({"role": "user", "content": user_input})
        history.append({"role": "assistant", "content": reply})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
