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
