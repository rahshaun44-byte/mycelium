"""Scoring logic of the Athena retrieval evaluation harness."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("athena_eval", ROOT / "ai_training/evaluation/athena_retrieval/eval_retrieval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_rank_is_first_expected_source():
    res = [{"source": "a"}, {"source": "b"}, {"source": "c"}]
    assert ev.score(res, {"b", "c"})[0] == 2
    assert ev.score(res, {"z"})[0] is None


def test_metrics_aggregate(monkeypatch):
    class Store:
        def __init__(self, db_path): pass
        def similarity_search(self, q, top_k):
            return [{"source": s} for s in {"q1": ["x"], "q2": ["y", "x"], "q3": ["y"]}[q]]
    class Mod: AthenaVectorStore = Store
    items = [{"id": i, "question": i, "kind": "k", "expected_sources": ["x"]} for i in ("q1", "q2", "q3")]
    o = ev.evaluate("t", Mod, Path("unused"), items)["overall"]
    assert o == {"n": 3, "hit@1": 0.333, "hit@5": 0.667, "mrr@10": 0.5}


def test_eval_set_is_well_formed():
    lines = (ROOT / "ai_training/evaluation/athena_retrieval/eval_set_v1.jsonl").read_text().splitlines()
    items = [json.loads(l) for l in lines if l.strip()]
    assert len(items) == 30 and len({i["id"] for i in items}) == 30
    for i in items:
        assert i["question"].strip() and i["expected_sources"] and i["kind"] in {"lexical", "paraphrase"}


def test_v2_scores_answerable_and_refusal_separately():
    spec2 = importlib.util.spec_from_file_location("athena_eval_v2", ROOT / "ai_training/evaluation/athena_retrieval/eval_retrieval_v2.py")
    v2 = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(v2)

    class Store:
        def __init__(self, db_path): pass
        def similarity_search(self, q, top_k):
            return {"a": [{"source": "x", "score": 0.80}], "u1": [{"source": "y", "score": 0.40}],
                    "u2": [{"source": "y", "score": 0.70}]}[q]
    class Mod: AthenaVectorStore = Store
    items = [{"id": "a", "question": "a", "kind": "lexical", "expected_sources": ["x"]},
             {"id": "u1", "question": "u1", "kind": "unanswerable", "expected_sources": [], "expected_behavior": "refuse"},
             {"id": "u2", "question": "u2", "kind": "unanswerable", "expected_sources": [], "expected_behavior": "refuse"}]
    r = v2.evaluate_v2("t", Mod, Path("unused"), items, refusal_threshold=0.58)
    assert r["overall"]["hit@1"] == 1.0 and r["answerable_count"] == 1
    assert r["unanswerable_summary"]["refusal_accuracy"] == 0.5  # u2 scores above threshold: would answer
