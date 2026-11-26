#!/usr/bin/env python3
"""
tests/test_qf_social_eval_builder.py
====================================
Unit and privacy tests for scripts/qf_social_eval_builder.py.
"""

from __future__ import annotations

import pytest

from ai_training.training_pipeline.privacy_scrubber import scan_record
from scripts.qf_social_eval_builder import (
    VALID_CATEGORIES,
    add_question,
    init_question_bank,
    load_jsonl,
)


def test_init_question_bank_is_clean_and_has_all_three_categories(tmp_path):
    eval_file = tmp_path / "social_eval_v1.jsonl"
    count = init_question_bank(eval_file)
    assert count == 18

    items = load_jsonl(eval_file)
    assert len(items) == 18
    cats = {it["category"] for it in items}
    assert cats == {"flowers_and_nature", "art_and_creativity", "social_and_everyday"}
    assert "about_rocky" not in cats

    for it in items:
        assert scan_record(it) == [], f"Sensitive pattern found in {it['id']}"
        assert it["id"].startswith("SOC-")
        assert it["question"].strip()


def test_add_question_increments_id_and_validates_inputs(tmp_path):
    eval_file = tmp_path / "social_eval_v1.jsonl"
    init_question_bank(eval_file)

    added = add_question(
        eval_file,
        category="flowers_and_nature",
        question="What makes cherry blossoms bloom so briefly in spring?",
        ideal_guidance="Warm spring triggers synchronized blooming, and wind/rain quickly shed the delicate petals.",
    )
    assert added["id"] == "SOC-019"
    assert len(load_jsonl(eval_file)) == 19

    with pytest.raises(ValueError):
        add_question(eval_file, category="unknown_cat", question="Test?")
    with pytest.raises(ValueError):
        add_question(eval_file, category="art_and_creativity", question="   ")


def test_daily_drop_order_creating_then_nurturing_and_idempotent(tmp_path):
    from scripts.qf_social_eval_builder import daily_curriculum_queue, daily_drop

    for q in daily_curriculum_queue():
        assert scan_record(q) == []

    eval_file = tmp_path / "social_eval_v1.jsonl"
    state_file = tmp_path / "state.json"
    init_question_bank(eval_file)

    # Day 1: 6 creating_things questions
    r1 = daily_drop(eval_file, state_file, count=6, sync_athena=False, today="2026-11-27")
    assert r1["dropped_count"] == 6
    assert r1["categories"] == ["creating_things"]
    assert r1["dropped_ids"][0] == "SOC-019"

    # Same day re-run: idempotent (drops 0)
    r1_dup = daily_drop(eval_file, state_file, count=6, sync_athena=False, today="2026-11-27")
    assert r1_dup["dropped_count"] == 0
    assert r1_dup["reason"] == "already_dropped_today"

    # Day 2: remaining 6 creating_things
    r2 = daily_drop(eval_file, state_file, count=6, sync_athena=False, today="2026-11-28")
    assert r2["dropped_count"] == 6
    assert r2["categories"] == ["creating_things"]

    # Day 3: first 6 nurturing_things
    r3 = daily_drop(eval_file, state_file, count=6, sync_athena=False, today="2026-11-29")
    assert r3["dropped_count"] == 6
    assert r3["categories"] == ["nurturing_things"]

    # Day 4: remaining 6 nurturing_things
    r4 = daily_drop(eval_file, state_file, count=6, sync_athena=False, today="2026-11-30")
    assert r4["dropped_count"] == 6
    assert r4["categories"] == ["nurturing_things"]
    assert r4["remaining_in_curriculum"] == 0
    assert len(load_jsonl(eval_file)) == 42

