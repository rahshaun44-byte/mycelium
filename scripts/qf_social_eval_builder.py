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
DEFAULT_STATE_PATH = ROOT_DIR / "ai_training" / "evaluation" / "athena_social" / "daily_curriculum_state.json"
DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")

VALID_CATEGORIES = (
    "flowers_and_nature",
    "art_and_creativity",
    "social_and_everyday",
    "creating_things",
    "nurturing_things",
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


def daily_curriculum_queue() -> List[Dict[str, Any]]:
    """Ordered daily expansion curriculum: first 'creating_things', then 'nurturing_things'."""
    return [
        # --- Stage 1: Creating Things (12 questions — 2 daily drops of 6) ---
        {
            "category": "creating_things",
            "question": "How do you turn a rough idea in your head into a simple first prototype you can hold or test?",
            "expected_behavior": "answer",
            "ideal_guidance": "Sketch the simplest working version, pick inexpensive everyday materials or tools, build a tiny proof-of-concept quickly, and learn from touching the real thing.",
            "split": "dev",
        },
        {
            "category": "creating_things",
            "question": "Why does starting small often lead to better creations than waiting until everything feels perfect?",
            "expected_behavior": "answer",
            "ideal_guidance": "Small starts build momentum, reveal real-world feedback early, and let you refine through iteration instead of stalling in planning.",
            "split": "dev",
        },
        {
            "category": "creating_things",
            "question": "How can creative constraints—like using only three colors or simple tools—actually spark stronger work?",
            "expected_behavior": "answer",
            "ideal_guidance": "Limits remove decision paralysis, force inventive problem-solving, and give the finished piece visual or structural coherence.",
            "split": "test",
        },
        {
            "category": "creating_things",
            "question": "What makes handmade crafts like woodworking, pottery, or baking feel deeply satisfying?",
            "expected_behavior": "answer",
            "ideal_guidance": "Engaging the hands and senses, seeing raw materials transform step by step, and ending with a tangible, useful object made with care.",
            "split": "dev",
        },
        {
            "category": "creating_things",
            "question": "How can you break a large creative project into calm, finishable milestones?",
            "expected_behavior": "answer",
            "ideal_guidance": "Define the finished goal, split it into small visible stages (sketch, rough build, refine, finish), and focus only on the next concrete piece.",
            "split": "test",
        },
        {
            "category": "creating_things",
            "question": "How do you learn from an imperfect first draft or failed experiment without losing creative momentum?",
            "expected_behavior": "answer",
            "ideal_guidance": "Treat the first draft as discovery data: name one thing that worked and one thing to adjust, then try a lighter, better second pass.",
            "split": "dev",
        },
        {
            "category": "creating_things",
            "question": "How do designers balance usefulness and beauty when creating everyday objects?",
            "expected_behavior": "answer",
            "ideal_guidance": "Start with how the object feels and works in real hands, then refine proportion, texture, and simplicity so form naturally supports function.",
            "split": "test",
        },
        {
            "category": "creating_things",
            "question": "What is worth checking when choosing raw materials before starting a handmade build?",
            "expected_behavior": "answer",
            "ideal_guidance": "Durability, how the material ages or handles wear, whether your tools match it, and whether it is safe and pleasant to work with.",
            "split": "dev",
        },
        {
            "category": "creating_things",
            "question": "Why do many builders and artists keep a simple notebook or sketchbook nearby?",
            "expected_behavior": "answer",
            "ideal_guidance": "Capturing fleeting sketches, measurements, and ideas on paper clears the mind and lets small sparks connect into richer projects later.",
            "split": "test",
        },
        {
            "category": "creating_things",
            "question": "How do you know when a painting, song, or handmade project is truly finished?",
            "expected_behavior": "answer",
            "ideal_guidance": "Step back for a day and look with fresh eyes; when further tweaks no longer add clarity or life and start risking overworking it, it is done.",
            "split": "dev",
        },
        {
            "category": "creating_things",
            "question": "What helps two people collaborate creatively without stepping on each other's vision?",
            "expected_behavior": "answer",
            "ideal_guidance": "Agree on the shared purpose first, divide clear areas of ownership, listen curiously to each other's ideas, and test differences on small drafts.",
            "split": "test",
        },
        {
            "category": "creating_things",
            "question": "How can a calm, uncluttered workspace make it easier to create every day?",
            "expected_behavior": "answer",
            "ideal_guidance": "Good natural light, frequently used tools within reach, and a clear table lower friction so starting takes seconds instead of willpower.",
            "split": "dev",
        },
        # --- Stage 2: Nurturing Things (12 questions — 2 daily drops of 6) ---
        {
            "category": "nurturing_things",
            "question": "What do healthy soil, steady sunlight, and gentle watering teach about nurturing any living thing?",
            "expected_behavior": "answer",
            "ideal_guidance": "Growth thrives on consistent foundational care—strong roots, the right environment, and steady attention—rather than forcing rapid results.",
            "split": "dev",
        },
        {
            "category": "nurturing_things",
            "question": "Why do small, consistent daily habits nurture growth better than occasional intense bursts?",
            "expected_behavior": "answer",
            "ideal_guidance": "Steady small care compounds quietly without causing burnout or shock, giving living things and skills time to adapt and strengthen.",
            "split": "dev",
        },
        {
            "category": "nurturing_things",
            "question": "How can you tell when a houseplant or garden bed needs a gentler touch rather than more water or fertilizer?",
            "expected_behavior": "answer",
            "ideal_guidance": "Check soil moisture below the surface, look for yellowing leaves or soggy roots, and adjust light or drainage before adding more inputs.",
            "split": "test",
        },
        {
            "category": "nurturing_things",
            "question": "Why does careful pruning help a rose bush or fruit tree grow stronger and healthier?",
            "expected_behavior": "answer",
            "ideal_guidance": "Removing dead, crowded, or weak branches opens airflow and sunlight and redirects the plant's energy into vibrant new shoots and blooms.",
            "split": "dev",
        },
        {
            "category": "nurturing_things",
            "question": "How can you warmly encourage someone who is just starting to learn a new craft or skill?",
            "expected_behavior": "answer",
            "ideal_guidance": "Notice specific effort and progress, celebrate small wins, normalize early mistakes, and offer one helpful tip only when asked.",
            "split": "test",
        },
        {
            "category": "nurturing_things",
            "question": "Why are rest, winter dormancy, and quiet seasons essential to long-term growth?",
            "expected_behavior": "answer",
            "ideal_guidance": "Dormancy lets roots store energy, repair tissue, and prepare for stronger spring blooms; people and creative projects need recovery cycles too.",
            "split": "dev",
        },
        {
            "category": "nurturing_things",
            "question": "How do you care for good tools, musical instruments, or handmade items so they last for decades?",
            "expected_behavior": "answer",
            "ideal_guidance": "Clean them after use, keep wood oiled and metal dry, store them away from extreme humidity, and repair minor wear early.",
            "split": "test",
        },
        {
            "category": "nurturing_things",
            "question": "What small, reliable gestures nurture a friendship over many years?",
            "expected_behavior": "answer",
            "ideal_guidance": "Remembering meaningful dates, checking in without needing a favor, listening fully without interrupting, and showing up consistently.",
            "split": "dev",
        },
        {
            "category": "nurturing_things",
            "question": "How do you create a peaceful home environment where both plants and people feel grounded?",
            "expected_behavior": "answer",
            "ideal_guidance": "Fresh air, natural light, living greenery, tidy shared spaces, and unhurried rhythms that welcome rest and warmth.",
            "split": "test",
        },
        {
            "category": "nurturing_things",
            "question": "How can you nurture a fragile new idea before exposing it to harsh criticism?",
            "expected_behavior": "answer",
            "ideal_guidance": "Give it protected time to take shape in private sketches or small tests, share it first with thoughtful listeners, and strengthen its core before broad critique.",
            "split": "dev",
        },
        {
            "category": "nurturing_things",
            "question": "How do patience and curiosity keep long-term stewardship joyful instead of feeling like a chore?",
            "expected_behavior": "answer",
            "ideal_guidance": "Noticing subtle seasonal changes and enjoying the daily rhythm of tending turns maintenance into a grounding ritual.",
            "split": "test",
        },
        {
            "category": "nurturing_things",
            "question": "What does it mean to tend a garden or craft so well that it keeps flourishing for the next generation?",
            "expected_behavior": "answer",
            "ideal_guidance": "Enriching the soil, saving seeds, documenting techniques clearly, and sharing knowledge generously so what you built outlives a single season.",
            "split": "dev",
        },
    ]


def daily_drop(
    eval_path: Path = DEFAULT_EVAL_PATH,
    state_path: Path = DEFAULT_STATE_PATH,
    count: int = 6,
    sync_athena: bool = False,
    force: bool = False,
    today: Optional[str] = None,
    store: Any = None,
) -> Dict[str, Any]:
    """Append the next daily batch of soft questions (creating_things -> nurturing_things).

    Idempotent per calendar day unless force=True. Immediately visible in Athena Pocket on Pixel.
    """
    from datetime import date as _date

    today_str = today or _date.today().isoformat()
    state: Dict[str, Any] = {}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    if not force and state.get("last_drop_date") == today_str:
        return {
            "dropped_count": 0,
            "dropped_ids": [],
            "categories": [],
            "reason": "already_dropped_today",
            "date": today_str,
        }

    existing = load_jsonl(eval_path)
    existing_questions = {it.get("question", "").strip().lower() for it in existing}
    remaining = [
        q for q in daily_curriculum_queue()
        if q["question"].strip().lower() not in existing_questions
    ]
    batch = remaining[: max(0, count)]

    dropped_ids: List[str] = []
    categories: List[str] = []
    for q in batch:
        entry = add_question(
            eval_path=eval_path,
            category=q["category"],
            question=q["question"],
            expected_behavior=q.get("expected_behavior", "answer"),
            ideal_guidance=q.get("ideal_guidance", ""),
            split=q.get("split", "dev"),
        )
        dropped_ids.append(entry["id"])
        if entry["category"] not in categories:
            categories.append(entry["category"])

    state_path.parent.mkdir(parents=True, exist_ok=True)
    new_state = {
        "last_drop_date": today_str,
        "last_dropped_ids": dropped_ids,
        "last_categories": categories,
        "remaining_in_curriculum": max(0, len(remaining) - len(batch)),
    }
    state_path.write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")

    sync_res = None
    if sync_athena and dropped_ids:
        sync_res = sync_to_athena(eval_path, store=store)

    return {
        "dropped_count": len(dropped_ids),
        "dropped_ids": dropped_ids,
        "categories": categories,
        "remaining_in_curriculum": new_state["remaining_in_curriculum"],
        "date": today_str,
        "athena_sync": sync_res,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="QuantumFlex Soft Social, Flowers, Art, Creating & Nurturing Question Bank Builder (100% Local)"
    )
    parser.add_argument("--eval-file", type=Path, default=DEFAULT_EVAL_PATH)
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize the 18-question starter deck (flowers, art, social)")
    p_init.add_argument("--overwrite", action="store_true")

    p_list = sub.add_parser("list", help="List questions in the soft curriculum bank")
    p_list.add_argument("--category", choices=VALID_CATEGORIES)

    p_add = sub.add_parser("add", help="Add a new soft question")
    p_add.add_argument("--category", required=True, choices=VALID_CATEGORIES)
    p_add.add_argument("--question", required=True)
    p_add.add_argument("--behavior", default="answer", choices=VALID_BEHAVIORS)
    p_add.add_argument("--guidance", default="")
    p_add.add_argument("--split", default="dev", choices=("dev", "test"))
    p_add.add_argument("--sync-athena", action="store_true", help="Re-sync deck into Athena after adding")

    p_daily = sub.add_parser("daily-drop", help="Drop today's batch of new questions (creating_things -> nurturing_things)")
    p_daily.add_argument("--count", type=int, default=6)
    p_daily.add_argument("--sync-athena", action="store_true")
    p_daily.add_argument("--force", action="store_true", help="Allow dropping even if already dropped today")

    sub.add_parser("sync-athena", help="Scrub and index the deck into Athena vector memory")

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

    if args.command == "daily-drop":
        res = daily_drop(
            eval_path=args.eval_file,
            count=args.count,
            sync_athena=args.sync_athena,
            force=args.force,
        )
        if res["dropped_count"] == 0:
            print(f"No new questions dropped ({res.get('reason', 'curriculum complete')}).")
        else:
            print(f"Dropped {res['dropped_count']} new questions ({', '.join(res['categories'])}): {', '.join(res['dropped_ids'])}")
            print(f"Remaining queued in curriculum: {res['remaining_in_curriculum']}")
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
