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
    assert cats == set(VALID_CATEGORIES)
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
