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


def _grounding():
    s = importlib.util.spec_from_file_location("athena_grounding", ROOT / "ai_training/evaluation/athena_retrieval/eval_grounding.py")
    g = importlib.util.module_from_spec(s)
    s.loader.exec_module(g)
    return g


PASSAGES = [{"source": "a.md", "content": "Unrelated text about CRC-32 checksums and frames."},
            {"source": "spec.md", "content": "## Bounds\n1. Maximum concurrent sessions: **64**.\n2. Evict after `30s`."}]


def test_grounding_accepts_markdown_stripped_quote_and_credits_true_passage():
    v = _grounding().verify({"answerable": True, "passage": 1, "quote": "Maximum concurrent sessions: 64."}, PASSAGES)
    assert v["decision"] == "answer" and v["source"] == "spec.md" and v["passage_mismatch"] is True


def test_grounding_rejects_paraphrase_and_invented_quote():
    g = _grounding()
    para = g.verify({"answerable": True, "passage": 2, "quote": "At most sixty-four sessions may run at the same time."}, PASSAGES)
    fake = g.verify({"answerable": True, "passage": 2, "quote": "Maximum concurrent sessions: 128 per node."}, PASSAGES)
    assert para["decision"] == "refuse" and fake["decision"] == "refuse"


def test_grounding_refusal_and_short_quote_are_refusals():
    g = _grounding()
    assert g.verify({"answerable": False}, PASSAGES)["reason"] == "model_refused"
    assert g.verify({"answerable": True, "passage": 2, "quote": "64"}, PASSAGES)["reason"] == "quote_too_short"
    assert g.verify("not json", PASSAGES)["decision"] == "refuse"


def test_grounding_summary_counts_false_refusals():
    rows = [{"expected_behavior": "answer", "decision": "refuse", "reason": "model_refused", "expected_sources": ["x"]},
            {"expected_behavior": "answer", "decision": "answer", "reason": "verified_quote", "source": "x", "expected_sources": ["x"]},
            {"expected_behavior": "refuse", "decision": "refuse", "reason": "model_refused", "expected_sources": []}]
    s = _grounding().summarise(rows)
    assert (s["refusal_accuracy"], s["false_refusal_rate"], s["grounded_rate"], s["right_source_rate"]) == (1.0, 0.5, 0.5, 1.0)
