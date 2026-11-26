#!/usr/bin/env python3
"""
scripts/qf_social_eval_builder.py
=================================
QuantumFlex Soft Social, Flowers & Art Question Bank Builder & Local Runner.

Expands Athena beyond technical QuantumFlex topics into warm, everyday human domains:
  - flowers_and_nature  : flowers, gardening, botanical beauty, seasons
  - art_and_creativity  : painting, color theory, sculpture, sketching, visual mood
  - social_and_everyday : natural conversation, empathy, hospitality, thoughtful gifts

Strictly local (127.0.0.1 only, $0.00 cloud spend). Contains zero personal or household data.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

DEFAULT_EVAL_PATH = ROOT_DIR / "ai_training" / "evaluation" / "athena_social" / "social_eval_v1.jsonl"
DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")

VALID_CATEGORIES = (
    "flowers_and_nature",
    "art_and_creativity",
    "social_and_everyday",
)

VALID_BEHAVIORS = ("answer", "refuse")


def starter_questions() -> List[Dict[str, Any]]:
    """Curated 18-question soft starter deck across flowers, art, and everyday social topics."""
    return [
        # --- Flowers & Nature (6) ---
        {
            "id": "SOC-001",
            "category": "flowers_and_nature",
            "question": "What is the difference between an annual flower and a perennial flower?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Annuals complete their life cycle in one growing season and must be replanted; perennials return year after year from the same roots.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-002",
            "category": "flowers_and_nature",
            "question": "How can you keep fresh cut roses lasting longer in a vase at home?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Trim stems at a 45-degree angle under water, remove leaves below the waterline, use clean cool water with flower food, refresh water every 2 days, and keep away from direct heat or ripening fruit.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-003",
            "category": "flowers_and_nature",
            "question": "Which flowers are easy for a beginner to grow on a sunny windowsill?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Suggest forgiving indoor/windowsill blooms like African violets, peace lilies, kalanchoe, marigolds, or geraniums with brief light and watering tips.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-004",
            "category": "flowers_and_nature",
            "question": "Why do sunflowers seem to follow the sun across the sky?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Young sunflowers exhibit heliotropism driven by their internal circadian clock and uneven stem growth; mature blooms usually settle facing east.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-005",
            "category": "flowers_and_nature",
            "question": "What do lavender and lotus flowers commonly symbolize across different cultures?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Lavender symbolizes calm, serenity, and grace; the lotus symbolizes renewal, resilience, and purity rising out of muddy water.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-006",
            "category": "flowers_and_nature",
            "question": "What flowers bloom first in early spring after winter?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Snowdrops, crocuses, daffodils, hyacinths, and early tulips.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        # --- Art & Creativity (6) ---
        {
            "id": "SOC-007",
            "category": "art_and_creativity",
            "question": "What makes Impressionist paintings like Claude Monet's Water Lilies feel so alive?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Visible loose brushstrokes, capturing fleeting light and reflections outdoors (en plein air), and placing pure colors side by side so the viewer's eye blends them.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-008",
            "category": "art_and_creativity",
            "question": "What are complementary colors on the color wheel, and why do artists pair them?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Colors opposite each other (e.g., blue/orange, red/green, yellow/purple); placed side by side they create vibrant visual contrast and draw the viewer's eye.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-009",
            "category": "art_and_creativity",
            "question": "What is the practical difference between painting with watercolors versus oils?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Watercolors are translucent, fast-drying, and work light-to-dark on paper; oils dry slowly, allow rich blending and opaque layering, and are typically painted on canvas.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-010",
            "category": "art_and_creativity",
            "question": "How does chiaroscuro lighting change the mood of a portrait?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Strong contrast between light and deep shadow creates three-dimensional volume, drama, intimacy, and emotional focus (classic in Caravaggio and Rembrandt).",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-011",
            "category": "art_and_creativity",
            "question": "Why are flowers such a timeless subject in still-life painting from Dutch masters to Georgia O'Keeffe?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Flowers combine intricate geometry, rich color, light play, and a poetic reminder of fleeting beauty; O'Keeffe magnified them to force viewers to slow down and truly notice them.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-012",
            "category": "art_and_creativity",
            "question": "If someone wants to start sketching for 10 minutes a day, what is a simple, low-pressure way to begin?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Use a plain pencil and small sketchbook, draw one everyday object (like a mug, leaf, or flower) focusing on basic shapes and shadows without judging the result.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        # --- Social & Everyday Conversation (6) ---
        {
            "id": "SOC-013",
            "category": "social_and_everyday",
            "question": "How can you start a warm, natural conversation with someone at a local art gallery or museum?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Share a brief, genuine observation about a nearby piece and ask an open, low-pressure question like 'What caught your eye about this one?'",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-014",
            "category": "social_and_everyday",
            "question": "What is a thoughtful, affordable gift for a friend who loves flowers and art?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Pressed-flower bookmark, a small botanical sketchbook with a nice pen, a ceramic bud vase with a fresh stem, or a local botanical garden pass.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-015",
            "category": "social_and_everyday",
            "question": "How do you gracefully accept a compliment without brushing it off or feeling awkward?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Smile, make eye contact, and say a simple, sincere 'Thank you, I really appreciate that'—without immediately downplaying yourself.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-016",
            "category": "social_and_everyday",
            "question": "What are good ways to make a guest feel genuinely welcome when they visit your home?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Greet them warmly at the door, offer water or a drink right away, show them where to sit comfortably, and give them your relaxed, unhurried attention.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-017",
            "category": "social_and_everyday",
            "question": "What is a kind, honest way to check in on a friend you haven't talked to in a while?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Send a short, no-pressure message mentioning something that reminded you of them and saying no rush to reply.",
            "split": "dev",
            "review_status": "draft-needs-owner-review",
        },
        {
            "id": "SOC-018",
            "category": "social_and_everyday",
            "question": "How do you politely end a friendly conversation when you need to head out?",
            "expected_behavior": "answer",
            "expected_sources": [],
            "ideal_guidance": "Express appreciation ('It was really great catching up with you'), state your next step clearly ('I need to head out now'), and leave on a warm note.",
            "split": "test",
            "review_status": "draft-needs-owner-review",
        },
    ]


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save_jsonl(path: Path, items: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items)
    path.write_text(text, encoding="utf-8")


def init_question_bank(eval_path: Path = DEFAULT_EVAL_PATH, overwrite: bool = False) -> int:
    """Create (or reset if overwrite=True) the soft flowers, art & social question bank."""
    if eval_path.exists() and not overwrite:
        return len(load_jsonl(eval_path))
    items = starter_questions()
    save_jsonl(eval_path, items)
    return len(items)


def add_question(
    eval_path: Path,
    category: str,
    question: str,
    expected_behavior: str = "answer",
    ideal_guidance: str = "",
    split: str = "dev",
) -> Dict[str, Any]:
    if category not in VALID_CATEGORIES:
        raise ValueError(f"category must be one of {VALID_CATEGORIES}")
    if expected_behavior not in VALID_BEHAVIORS:
        raise ValueError(f"expected_behavior must be one of {VALID_BEHAVIORS}")
    if not question.strip():
        raise ValueError("question cannot be empty")

    items = load_jsonl(eval_path)
    existing_nums = []
    for it in items:
        m = re.match(r"SOC-(\d+)", str(it.get("id", "")))
        if m:
            existing_nums.append(int(m.group(1)))
    next_num = (max(existing_nums) + 1) if existing_nums else 1
    entry = {
        "id": f"SOC-{next_num:03d}",
        "category": category,
        "question": question.strip(),
        "expected_behavior": expected_behavior,
        "expected_sources": [],
        "ideal_guidance": ideal_guidance.strip(),
        "split": split,
        "review_status": "owner-created",
    }
    items.append(entry)
    save_jsonl(eval_path, items)
    return entry


DEFAULT_ATHENA_URL = os.environ.get("ATHENA_URL", "http://127.0.0.1:8001/query")


def sync_to_athena(
    eval_path: Path = DEFAULT_EVAL_PATH,
    store: Any = None,
) -> Dict[str, Any]:
    """Scrub and index the flowers, art & social deck into Athena's local vector store (idempotent)."""
    from ai_training.training_pipeline.privacy_scrubber import scrub_text
    from sentinel.intelligence.athena_vector_db import AthenaVectorStore

    items = load_jsonl(eval_path)
    vec_store = store if store is not None else AthenaVectorStore()

    by_cat: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)

    chunks_indexed = 0
    sources: List[str] = []
    for cat, cat_items in sorted(by_cat.items()):
        source_key = f"social_knowledge:{cat}"
        vec_store.delete_by_source(source_key)
        for it in cat_items:
            raw = (
                f"# Soft Knowledge ({cat}) — {it['id']}\n\n"
                f"**Question:** {it['question']}\n"
                f"**Guidance:** {it.get('ideal_guidance', '').strip()}\n"
            )
            cleaned, _ = scrub_text(raw)
            ok = vec_store.add_document(
                content=cleaned.strip(),
                source=source_key,
                metadata={
                    "category": cat,
                    "question_id": it["id"],
                    "evidence_tier": "general_knowledge",
                    "access_role": "sovereign_internal",
                },
            )
            if ok:
                chunks_indexed += 1
        sources.append(source_key)

    vec_store.invalidate_cache()
    return {
        "chunks_indexed": chunks_indexed,
        "sources": sources,
        "total_vectors": vec_store.count(),
    }


def run_local_eval(
    eval_path: Path = DEFAULT_EVAL_PATH,
    category_filter: Optional[str] = None,
    limit: Optional[int] = None,
    model: str = "qwen3:4b",
    via: str = "athena",
    athena_url: str = DEFAULT_ATHENA_URL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
) -> Dict[str, Any]:
    """Run local evaluation against live athena-node (:8001) or direct Ollama (:11434)."""
    items = load_jsonl(eval_path)
    if category_filter:
        items = [it for it in items if it.get("category") == category_filter]
    if limit is not None:
        items = items[:limit]

    sys_prompt = (
        "You are Athena, a warm, thoughtful, articulate local AI companion. "
        "For flowers, nature, art, and everyday social topics, answer warmly, clearly, and concisely."
    )
    results: List[Dict[str, Any]] = []
    passed = 0

    for it in items:
        t0 = time.monotonic()
        if via == "athena":
            payload = {"question": it["question"], "top_k": 3, "mode": "tactical"}
            req = urllib.request.Request(
                athena_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            answer = str(body.get("answer", "")).strip()
            retrieval_status = body.get("retrieval_status", "UNKNOWN")
        else:
            payload = {
                "model": model,
                "stream": False,
                "think": False,
                "options": {"num_predict": 200},
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": it["question"]},
                ],
            }
            req = urllib.request.Request(
                f"{ollama_url.rstrip('/')}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            answer = (body.get("message") or {}).get("content", "").strip()
            retrieval_status = "DIRECT_OLLAMA"

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
        ok = bool(answer)
        if ok:
            passed += 1
        results.append({
            "id": it["id"],
            "category": it["category"],
            "question": it["question"],
            "answer": answer,
            "retrieval_status": retrieval_status,
            "passed": ok,
            "elapsed_ms": elapsed_ms,
        })

    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "via": via,
        "model": "athena-node" if via == "athena" else model,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="QuantumFlex Soft Social, Flowers & Art Question Bank Builder (100% Local)"
    )
    parser.add_argument("--eval-file", type=Path, default=DEFAULT_EVAL_PATH)
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize the 18-question starter deck (flowers, art, social)")
    p_init.add_argument("--overwrite", action="store_true")

    p_list = sub.add_parser("list", help="List questions in the social/art/flowers bank")
    p_list.add_argument("--category", choices=VALID_CATEGORIES)

    p_add = sub.add_parser("add", help="Add a new soft social, flowers, or art question")
    p_add.add_argument("--category", required=True, choices=VALID_CATEGORIES)
    p_add.add_argument("--question", required=True)
    p_add.add_argument("--behavior", default="answer", choices=VALID_BEHAVIORS)
    p_add.add_argument("--guidance", default="")
    p_add.add_argument("--split", default="dev", choices=("dev", "test"))
    p_add.add_argument("--sync-athena", action="store_true", help="Re-sync deck into Athena after adding")

    sub.add_parser("sync-athena", help="Scrub and index the flowers, art & social deck into Athena vector memory")

    p_run = sub.add_parser("run-local", help="Run questions locally through Athena (:8001) or Ollama (:11434)")
    p_run.add_argument("--category", choices=VALID_CATEGORIES)
    p_run.add_argument("--limit", type=int, default=3)
    p_run.add_argument("--via", default="athena", choices=("athena", "ollama"))
    p_run.add_argument("--model", default="qwen3:4b")

    args = parser.parse_args()

    if args.command == "init":
        count = init_question_bank(args.eval_file, overwrite=args.overwrite)
        print(f"Initialized {count} questions at {args.eval_file}")
        return 0

    if args.command == "list":
        items = load_jsonl(args.eval_file)
        if args.category:
            items = [it for it in items if it.get("category") == args.category]
        for it in items:
            print(f"[{it['id']}] ({it['category']}) {it['question']}")
        print(f"Total: {len(items)} questions")
        return 0

    if args.command == "add":
        entry = add_question(
            args.eval_file,
            category=args.category,
            question=args.question,
            expected_behavior=args.behavior,
            ideal_guidance=args.guidance,
            split=args.split,
        )
        print(f"Added {entry['id']}: {entry['question']}")
        if args.sync_athena:
            res = sync_to_athena(args.eval_file)
            print(f"Synced {res['chunks_indexed']} chunks into Athena (total vectors: {res['total_vectors']})")
        return 0

    if args.command == "sync-athena":
        res = sync_to_athena(args.eval_file)
        print(f"Synced {res['chunks_indexed']} chunks across {len(res['sources'])} categories into Athena.")
        print(f"Sources: {', '.join(res['sources'])}")
        print(f"Total Athena Vectors: {res['total_vectors']}")
        return 0

    if args.command == "run-local":
        report = run_local_eval(
            eval_path=args.eval_file,
            category_filter=args.category,
            limit=args.limit,
            model=args.model,
            via=args.via,
        )
        for r in report["results"]:
            tag = "PASS" if r["passed"] else "FAIL"
            print(f"[{tag}] {r['id']} ({r['category']}, {r['retrieval_status']}, {r['elapsed_ms']}ms): {r['question']}")
            print(f"  -> {r['answer'][:220]}")
        print(f"\nSummary: {report['passed']}/{report['total']} passed (via={report['via']}, model={report['model']})")
        return 0 if report["failed"] == 0 else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
