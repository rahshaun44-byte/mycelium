"""Post-run analysis for logs/v3_6_5_smoke_diagfix/ (read-only over the run's outputs).

For every saved Developer draft: SHA-256, structural similarity to the previous attempt and to
attempt 0 (normalized text and AST node sequence), the public-test result the pipeline saw, and
the hidden-test result measured *after* the run, exactly as the harness runs hidden tests
(draft at src/<module>.py, PYTHONPATH=src, pytest <hidden file> -v). Hidden results are
evaluation only: they never reach the pipeline.

Also: every model call from the per-call log line (agent, model, node, sampling options, latency),
and peak RAM from ram_samples.csv. Writes analysis.json next to this file.
"""
from __future__ import annotations

import ast
import csv
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("/home/quant/mycelium")
RUN = Path(__file__).resolve().parent  # resolves correctly after relocation into logs/v3_6_5_smoke/
HIDDEN = {
    "merkle-tree": ("merkle_tree", ROOT / "benchmarks/v3_2_hidden_tests/test_hidden_t05_merkle_tree.py"),
    "interval-set": ("interval_set", ROOT / "benchmarks/v3_2_hidden_tests/test_hidden_t06_interval_set.py"),
}
CALL_RE = re.compile(
    r"^(?P<ts>\S+ \S+) \[INFO\] \[PROVIDER:ollama\] call agent=(?P<agent>\S+) model=(?P<model>\S+) "
    r"node=(?P<node>\S+) options=(?P<options>\{.*?\}) latency_ms=(?P<lat>\d+) tokens_out=(?P<tok>\d+)"
)


def norm_lines(src: str) -> list[str]:
    return [l.strip() for l in src.splitlines() if l.strip() and not l.strip().startswith("#")]


def ast_seq(src: str):
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    out: list[str] = []

    def visit(n):
        out.append(type(n).__name__)
        for c in ast.iter_child_nodes(n):
            visit(c)
    visit(tree)
    return out


def ratio(a, b):
    if a is None or b is None:
        return None
    return round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 3)


def hidden_result(module: str, hidden_file: Path, code: str) -> dict:
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src"
        src.mkdir()
        (src / f"{module}.py").write_text(code, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(src))
        res = subprocess.run([str(ROOT / "venv/bin/pytest"), str(hidden_file), "-v", "-p", "no:cacheprovider"],
                             cwd=td, env=env, capture_output=True, text=True, timeout=60)
    passed = sum(1 for l in res.stdout.splitlines() if " PASSED" in l)
    failed = sum(1 for l in res.stdout.splitlines() if " FAILED" in l or " ERROR" in l)
    return {"all_passed": res.returncode == 0, "passed": passed, "failed": failed}


def analyse_task(task_dir: Path) -> dict:
    key = next(k for k in HIDDEN if k in task_dir.name)
    module, hidden_file = HIDDEN[key]
    events = [json.loads(l) for l in (task_dir / "attempts.jsonl").read_text().splitlines()]
    drafts = [e for e in events if e["event"] == "draft"]
    tests = {e["attempt"]: e for e in events if e["event"] == "public_tests"}
    rows, codes = [], []
    for d in drafts:
        code = (task_dir / d["file"]).read_text(encoding="utf-8")
        codes.append(code)
        prev = codes[-2] if len(codes) > 1 else None
        t = tests.get(d["attempt"], {})
        rows.append({
            "attempt": d["attempt"], "kind": d["kind"], "sha256": d["sha256"][:12],
            "identical_to_previous": prev is not None and hashlib.sha256(prev.encode()).hexdigest() == d["sha256"],
            "text_sim_prev": ratio(norm_lines(prev), norm_lines(code)) if prev is not None else None,
            "ast_sim_prev": ratio(ast_seq(prev), ast_seq(code)) if prev is not None else None,
            "text_sim_attempt0": ratio(norm_lines(codes[0]), norm_lines(code)),
            "ast_sim_attempt0": ratio(ast_seq(codes[0]), ast_seq(code)),
            "lines": len(norm_lines(code)),
            "temperature": (d.get("sampling_options") or {}).get("temperature"),
            "seed": (d.get("sampling_options") or {}).get("seed"),
            "latency_s": round((d.get("latency_ms") or 0) / 1000, 1),
            "tokens_out": d.get("output_tokens"),
            "node": d.get("node"),
            "public_status": t.get("status"),
            "public_failure_signature": t.get("failure_signature"),
            "hidden": hidden_result(module, hidden_file, code),
        })
    return {"task": task_dir.name, "attempts": rows}


def calls() -> list[dict]:
    out = []
    for line in (RUN / "execution.log").read_text(errors="replace").splitlines():
        m = CALL_RE.match(line)
        if m:
            out.append({"ts": m["ts"], "agent": m["agent"], "model": m["model"], "node": m["node"],
                        "options": json.loads(m["options"]), "latency_s": round(int(m["lat"]) / 1000, 1),
                        "tokens_out": int(m["tok"])})
    return out


def ram() -> dict:
    rows = list(csv.DictReader((RUN / "ram_samples.csv").open()))
    if not rows:
        return {}
    gib = lambda kib: round(int(kib) / 1048576, 2)  # noqa: E731
    return {
        "samples": len(rows), "first_ts": float(rows[0]["ts"]), "last_ts": float(rows[-1]["ts"]),
        "mem_total_gib": gib(rows[0]["mem_total_kib"]),
        "peak_mem_used_gib": gib(max(int(r["mem_used_kib"]) for r in rows)),
        "min_mem_available_gib": gib(min(int(r["mem_available_kib"]) for r in rows)),
        "peak_swap_used_gib": gib(max(int(r["swap_used_kib"]) for r in rows)),
        "peak_ollama_rss_gib": gib(max(int(r["ollama_rss_kib"]) for r in rows)),
        "models_seen_loaded": sorted({p.split("=")[0] for r in rows for p in r["ollama_loaded"].split(";") if "=" in p}),
    }


def main() -> int:
    # Scored tasks only; the harness's unscored offline-recovery probe is reported separately.
    tasks = [analyse_task(d) for d in sorted((RUN / "drafts").iterdir())
             if (d / "attempts.jsonl").exists() and d.name.startswith("exp_c_diverse_verifier-r1-bench-")]
    result = {"tasks": tasks, "calls": calls(), "ram": ram()}
    (RUN / "analysis.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=1)[:20000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
