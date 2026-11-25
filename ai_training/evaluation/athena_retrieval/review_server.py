#!/usr/bin/env python3
"""
QuantumFlex AI Training Factory — Athena Eval Set Owner Review Server.

Provides a private, loopback-only (127.0.0.1) web UI for Rocky to review the
168 questions in `eval_set_v3.jsonl`.
Verdicts persist to `eval_set_v3.owner_review.jsonl`.
NEVER modifies `eval_set_v3.jsonl`.

Usage:
  python3 review_server.py [--port 8765] [--host 127.0.0.1]
"""

import argparse
import json
import os
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
EVAL_SET_PATH = HERE / "eval_set_v3.jsonl"
REVIEW_OUT_PATH = HERE / "eval_set_v3.owner_review.jsonl"
SNAP_DIR = Path.home() / "qf-private" / "athena-eval-snapshots"
FALLBACK_DB = REPO / "sentinel" / "intelligence" / "athena_vectors.db"

_DATA_LOCK = threading.Lock()


def get_latest_snapshot() -> Optional[Path]:
    if SNAP_DIR.is_dir():
        snaps = sorted(SNAP_DIR.glob("athena_vectors-*.db"))
        if snaps:
            return snaps[-1]
    if FALLBACK_DB.is_file():
        return FALLBACK_DB
    return None


def fetch_source_previews(sources: List[str], snapshot_path: Optional[Path]) -> Dict[str, str]:
    previews = {}
    if not snapshot_path or not snapshot_path.is_file() or not sources:
        return previews

    try:
        conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
        cur = conn.cursor()
        for src in sources:
            try:
                cur.execute("SELECT content FROM neural_chunks WHERE source = ? LIMIT 1", (src,))
                row = cur.fetchone()
                if row and row[0]:
                    previews[src] = row[0][:600].strip()
            except Exception:
                continue
        conn.close()
    except Exception:
        pass
    return previews


class ReviewDataManager:
    def __init__(self, eval_set_file: Path = EVAL_SET_PATH, review_file: Path = REVIEW_OUT_PATH,
                 reviewer: str = "unattributed"):
        # Who this server records verdicts as. Only "owner" makes apply_review label a verdict
        # owner-reviewed; the owner starts the server with --reviewer owner.
        self.reviewer = reviewer
        self.eval_set_file = eval_set_file
        self.review_file = review_file
        self.snapshot_path = get_latest_snapshot()
        self.questions: List[Dict[str, Any]] = []
        self.verdicts: Dict[str, Dict[str, Any]] = {}
        self.source_previews_cache: Dict[str, str] = {}
        self._last_review_mtime = 0.0
        self.reload_data()

    def reload_data(self):
        with _DATA_LOCK:
            # 1. Load questions
            self.questions = []
            if self.eval_set_file.is_file():
                for line in self.eval_set_file.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        try:
                            self.questions.append(json.loads(line))
                        except Exception:
                            continue

            # 2. Load existing owner verdicts
            self.verdicts = {}
            if self.review_file.is_file():
                self._last_review_mtime = self.review_file.stat().st_mtime
                for line in self.review_file.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        try:
                            entry = json.loads(line)
                            qid = entry.get("id")
                            if qid:
                                self.verdicts[qid] = entry
                        except Exception:
                            continue
            else:
                self._last_review_mtime = 0.0

            # 3. Cache source previews for all expected sources
            all_sources = set()
            for q in self.questions:
                for s in q.get("expected_sources", []):
                    all_sources.add(s)

            self.source_previews_cache = fetch_source_previews(list(all_sources), self.snapshot_path)

    def record_verdict(self, qid: str, verdict: str, note: str = "", edited_fields: Dict[str, Any] = None) -> Dict[str, Any]:
        with _DATA_LOCK:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            entry = {
                "id": qid,
                "verdict": verdict,
                "note": note.strip() if note else "",
                "edited_fields": edited_fields or {},
                "reviewed_at": now,
                "reviewer": self.reviewer,
            }
            self.verdicts[qid] = entry

            # Atomic append to review file
            self.review_file.parent.mkdir(parents=True, exist_ok=True)
            with self.review_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

            return entry

    def delete_verdict(self, qid: str) -> bool:
        with _DATA_LOCK:
            if qid in self.verdicts:
                del self.verdicts[qid]
                # Rewrite verdicts file
                lines = [json.dumps(v, ensure_ascii=False) for v in self.verdicts.values()]
                self.review_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
                return True
            return False

    def get_payload(self) -> Dict[str, Any]:
        if self.review_file.is_file():
            try:
                curr_mtime = self.review_file.stat().st_mtime
                if curr_mtime != self._last_review_mtime:
                    self.reload_data()
            except Exception:
                pass

        with _DATA_LOCK:
            # Calculate stats
            total = len(self.questions)
            reviewed_count = len(self.verdicts)
            counts = {
                "approve": sum(1 for v in self.verdicts.values() if v.get("verdict") == "approve"),
                "flag": sum(1 for v in self.verdicts.values() if v.get("verdict") == "flag"),
                "rewrite": sum(1 for v in self.verdicts.values() if v.get("verdict") == "rewrite"),
                "wrong_behavior": sum(1 for v in self.verdicts.values() if v.get("verdict") == "wrong_behavior"),
            }
            unreviewed = total - reviewed_count

            # Attach previews to questions
            augmented_questions = []
            for q in self.questions:
                q_copy = dict(q)
                sources = q.get("expected_sources", [])
                q_copy["source_snippets"] = {s: self.source_previews_cache.get(s, "") for s in sources}
                augmented_questions.append(q_copy)

            return {
                "questions": augmented_questions,
                "verdicts": self.verdicts,
                "snapshot": self.snapshot_path.name if self.snapshot_path else "none",
                "stats": {
                    "total": total,
                    "reviewed": reviewed_count,
                    "unreviewed": unreviewed,
                    "counts": counts,
                    "pct_reviewed": round((reviewed_count / total * 100), 1) if total else 0.0,
                },
            }


DATA_MGR = ReviewDataManager()


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>QuantumFlex • Athena 168 Eval Review</title>
<style>
  :root {
    --bg-primary: #0a0e14;
    --bg-secondary: #121820;
    --bg-card: #18202c;
    --bg-card-hover: #1f2937;
    --border: #263345;
    --text-primary: #e6edf3;
    --text-muted: #8b949e;
    --text-dim: #545d68;
    --accent-blue: #38bdf8;
    --accent-green: #22c55e;
    --accent-amber: #f59e0b;
    --accent-red: #ef4444;
    --accent-purple: #a855f7;
    --font-mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
    --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg-primary);
    color: var(--text-primary);
    font-family: var(--font-sans);
    line-height: 1.5;
    min-height: 100vh;
    display: flex;
    flex-direction: column;
  }
  header {
    background: var(--bg-secondary);
    border-bottom: 1px solid var(--border);
    padding: 16px 24px;
    position: sticky;
    top: 0;
    z-index: 100;
  }
  .header-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .brand h1 {
    font-size: 1.15rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .badge-tag {
    font-family: var(--font-mono);
    font-size: 0.72rem;
    padding: 2px 8px;
    border-radius: 999px;
    font-weight: 600;
    text-transform: uppercase;
  }
  .badge-blue { background: rgba(56, 189, 248, 0.15); color: var(--accent-blue); border: 1px solid rgba(56, 189, 248, 0.3); }
  .badge-green { background: rgba(34, 197, 94, 0.15); color: var(--accent-green); border: 1px solid rgba(34, 197, 94, 0.3); }
  .badge-amber { background: rgba(245, 158, 11, 0.15); color: var(--accent-amber); border: 1px solid rgba(245, 158, 11, 0.3); }
  .badge-purple { background: rgba(168, 85, 247, 0.15); color: var(--accent-purple); border: 1px solid rgba(168, 85, 247, 0.3); }
  .badge-gray { background: rgba(139, 148, 158, 0.15); color: var(--text-muted); border: 1px solid var(--border); }
  .progress-wrap {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .progress-bar-bg {
    width: 100%;
    height: 8px;
    background: var(--bg-primary);
    border-radius: 999px;
    overflow: hidden;
    border: 1px solid var(--border);
  }
  .progress-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--accent-blue), var(--accent-green));
    width: 0%;
    transition: width 0.3s ease;
  }
  .progress-meta {
    display: flex;
    justify-content: space-between;
    font-size: 0.82rem;
    color: var(--text-muted);
  }
  .stats-badges {
    display: flex;
    gap: 8px;
  }
  .filter-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
    background: var(--bg-secondary);
    border-bottom: 1px solid var(--border);
    padding: 10px 24px;
    font-size: 0.85rem;
  }
  .filter-group {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .filter-group label {
    color: var(--text-muted);
    font-size: 0.78rem;
    text-transform: uppercase;
    font-weight: 600;
  }
  select, input[type="text"] {
    background: var(--bg-primary);
    color: var(--text-primary);
    border: 1px solid var(--border);
    padding: 5px 10px;
    border-radius: 6px;
    font-size: 0.85rem;
    outline: none;
  }
  select:focus, input[type="text"]:focus {
    border-color: var(--accent-blue);
  }
  .view-toggle {
    margin-left: auto;
    display: flex;
    gap: 4px;
    background: var(--bg-primary);
    padding: 2px;
    border-radius: 6px;
    border: 1px solid var(--border);
  }
  .view-btn {
    background: transparent;
    border: none;
    color: var(--text-muted);
    padding: 4px 10px;
    border-radius: 4px;
    cursor: pointer;
    font-size: 0.8rem;
  }
  .view-btn.active {
    background: var(--bg-card);
    color: var(--text-primary);
    font-weight: 600;
  }
  main {
    flex: 1;
    max-width: 1080px;
    width: 100%;
    margin: 0 auto;
    padding: 24px;
  }
  /* Card View */
  .card-container {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .q-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 24px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    position: relative;
  }
  .q-card-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
  }
  .q-id-group {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .q-id {
    font-family: var(--font-mono);
    font-size: 1.1rem;
    font-weight: 700;
    color: var(--accent-blue);
  }
  .q-text {
    font-size: 1.25rem;
    font-weight: 600;
    color: var(--text-primary);
    line-height: 1.4;
  }
  .q-meta-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 12px;
    background: var(--bg-secondary);
    padding: 14px;
    border-radius: 8px;
    border: 1px solid var(--border);
    font-size: 0.85rem;
  }
  .meta-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .meta-label {
    font-size: 0.72rem;
    color: var(--text-muted);
    text-transform: uppercase;
    font-weight: 600;
  }
  .meta-val {
    font-family: var(--font-mono);
    color: var(--text-primary);
  }
  .sources-section {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .sources-title {
    font-size: 0.85rem;
    font-weight: 600;
    color: var(--text-muted);
    text-transform: uppercase;
    display: flex;
    justify-content: space-between;
  }
  .source-box {
    background: var(--bg-primary);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px 14px;
    font-size: 0.85rem;
  }
  .source-name {
    font-family: var(--font-mono);
    color: var(--accent-blue);
    font-weight: 600;
    margin-bottom: 4px;
  }
  .source-snippet {
    color: var(--text-muted);
    font-size: 0.82rem;
    font-family: var(--font-mono);
    white-space: pre-wrap;
    background: rgba(0, 0, 0, 0.2);
    padding: 8px;
    border-radius: 4px;
    border-left: 3px solid var(--accent-blue);
  }
  .actions-row {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-top: 8px;
    padding-top: 16px;
    border-top: 1px solid var(--border);
  }
  .btn {
    border: none;
    padding: 10px 18px;
    border-radius: 8px;
    font-size: 0.9rem;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    transition: all 0.15s ease;
  }
  .btn-approve { background: #166534; color: #bbf7d0; }
  .btn-approve:hover { background: #15803d; }
  .btn-flag { background: #854d0e; color: #fef08a; }
  .btn-flag:hover { background: #a16207; }
  .btn-rewrite { background: #1e40af; color: #bfdbfe; }
  .btn-rewrite:hover { background: #1d4ed8; }
  .btn-behavior { background: #6b21a8; color: #e9d5ff; }
  .btn-behavior:hover { background: #7e22ce; }
  .btn-nav { background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border); }
  .btn-nav:hover { background: var(--bg-card-hover); }
  .kbd {
    background: rgba(0, 0, 0, 0.3);
    padding: 1px 5px;
    border-radius: 4px;
    font-family: var(--font-mono);
    font-size: 0.75rem;
    border: 1px solid rgba(255, 255, 255, 0.15);
  }
  .card-nav {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: 12px;
  }
  /* Verdict Status Banner */
  .verdict-banner {
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .banner-approve { background: rgba(34, 197, 94, 0.12); border: 1px solid rgba(34, 197, 94, 0.3); color: #86efac; }
  .banner-flag { background: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.3); color: #fde047; }
  .banner-rewrite { background: rgba(56, 189, 248, 0.12); border: 1px solid rgba(56, 189, 248, 0.3); color: #7dd3fc; }
  .banner-wrong_behavior { background: rgba(168, 85, 247, 0.12); border: 1px solid rgba(168, 85, 247, 0.3); color: #d8b4fe; }
  /* Modal dialog */
  .modal-overlay {
    position: fixed;
    top: 0; left: 0; right: 0; bottom: 0;
    background: rgba(0, 0, 0, 0.75);
    display: none;
    align-items: center;
    justify-content: center;
    z-index: 1000;
  }
  .modal-overlay.active { display: flex; }
  .modal {
    background: var(--bg-secondary);
    border: 1px solid var(--border);
    border-radius: 12px;
    width: 90%;
    max-width: 600px;
    padding: 24px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .modal h3 { font-size: 1.1rem; }
  .modal textarea {
    width: 100%;
    min-height: 100px;
    background: var(--bg-primary);
    border: 1px solid var(--border);
    color: var(--text-primary);
    padding: 10px;
    border-radius: 6px;
    font-family: inherit;
    font-size: 0.9rem;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
  }
  /* Table View */
  .table-container {
    display: none;
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow-x: auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    text-align: left;
  }
  th, td {
    padding: 10px 14px;
    border-bottom: 1px solid var(--border);
  }
  th { background: var(--bg-secondary); color: var(--text-muted); font-size: 0.75rem; text-transform: uppercase; }
  tr:hover { background: var(--bg-card-hover); cursor: pointer; }
</style>
</head>
<body>

<header>
  <div class="header-top">
    <div class="brand">
      <h1>QuantumFlex • Athena Eval Review <span class="badge-tag badge-blue">eval_set_v3</span></h1>
    </div>
    <div class="stats-badges" id="statsBadges"></div>
  </div>
  <div class="progress-wrap">
    <div class="progress-bar-bg">
      <div class="progress-bar-fill" id="progressBar"></div>
    </div>
    <div class="progress-meta">
      <span id="progressText">Loading questions...</span>
      <span id="snapshotText" style="font-family: var(--font-mono); font-size: 0.75rem;"></span>
    </div>
  </div>
</header>

<div class="filter-bar">
  <div class="filter-group">
    <label>Split</label>
    <select id="splitFilter">
      <option value="all">All (168)</option>
      <option value="test">Test (92)</option>
      <option value="dev">Dev (76)</option>
    </select>
  </div>
  <div class="filter-group">
    <label>Status</label>
    <select id="statusFilter">
      <option value="unreviewed">Unreviewed Only</option>
      <option value="all">All Items</option>
      <option value="reviewed">Reviewed Only</option>
      <option value="approve">Approved</option>
      <option value="flag">Flagged</option>
      <option value="rewrite">Rewritten</option>
      <option value="wrong_behavior">Behavior Changed</option>
    </select>
  </div>
  <div class="filter-group">
    <label>Kind</label>
    <select id="kindFilter">
      <option value="all">All Kinds</option>
      <option value="lexical">Lexical</option>
      <option value="paraphrase">Paraphrase</option>
      <option value="ambiguous">Ambiguous</option>
      <option value="unanswerable">Unanswerable</option>
      <option value="unanswerable_near_miss">Near Miss</option>
    </select>
  </div>
  <div class="filter-group" style="flex: 1; min-width: 180px;">
    <input type="text" id="searchInput" placeholder="Search questions, sources, IDs..." style="width: 100%;">
  </div>
  <div class="view-toggle">
    <button class="view-btn active" id="btnCardView" onclick="setViewMode('card')">Card</button>
    <button class="view-btn" id="btnTableView" onclick="setViewMode('table')">List</button>
  </div>
</div>

<main>
  <!-- Card View -->
  <div id="cardView" class="card-container">
    <div class="q-card" id="activeCard">
      <!-- Populated by JS -->
    </div>
    <div class="card-nav">
      <button class="btn btn-nav" onclick="prevQuestion()"><span class="kbd">J</span> Previous</button>
      <span id="cardNavCounter" style="font-family: var(--font-mono); font-size: 0.85rem; color: var(--text-muted);"></span>
      <button class="btn btn-nav" onclick="nextQuestion()">Next <span class="kbd">K</span></button>
    </div>
  </div>

  <!-- Table View -->
  <div id="tableView" class="table-container">
    <table>
      <thead>
        <tr>
          <th>ID</th>
          <th>Split</th>
          <th>Behavior</th>
          <th>Kind</th>
          <th>Question</th>
          <th>Verdict</th>
        </tr>
      </thead>
      <tbody id="tableBody"></tbody>
    </table>
  </div>
</main>

<!-- Action Modals -->
<div class="modal-overlay" id="flagModal">
  <div class="modal">
    <h3>Flag Question for Revision</h3>
    <p style="font-size: 0.85rem; color: var(--text-muted);">Add an optional note explaining why this question is flagged (e.g., ambiguous wording, misleading premise, wrong facts):</p>
    <textarea id="flagNote" placeholder="Enter reason for flag..."></textarea>
    <div class="modal-actions">
      <button class="btn btn-nav" onclick="closeModal('flagModal')">Cancel</button>
      <button class="btn btn-flag" onclick="submitFlag()">Save Flag</button>
    </div>
  </div>
</div>

<div class="modal-overlay" id="rewriteModal">
  <div class="modal">
    <h3>Rewrite Question or Sources</h3>
    <div style="display: flex; flex-direction: column; gap: 8px;">
      <label style="font-size: 0.78rem; text-transform: uppercase; color: var(--text-muted); font-weight: 600;">Question Text</label>
      <textarea id="rewriteQuestion" style="min-height: 70px;"></textarea>
    </div>
    <div style="display: flex; flex-direction: column; gap: 8px;">
      <label style="font-size: 0.78rem; text-transform: uppercase; color: var(--text-muted); font-weight: 600;">Expected Sources (comma or newline separated)</label>
      <textarea id="rewriteSources" style="min-height: 60px; font-family: var(--font-mono); font-size: 0.8rem;"></textarea>
    </div>
    <div style="display: flex; flex-direction: column; gap: 8px;">
      <label style="font-size: 0.78rem; text-transform: uppercase; color: var(--text-muted); font-weight: 600;">Note / Rationale</label>
      <input type="text" id="rewriteNote" placeholder="Reason for rewrite...">
    </div>
    <div class="modal-actions">
      <button class="btn btn-nav" onclick="closeModal('rewriteModal')">Cancel</button>
      <button class="btn btn-rewrite" onclick="submitRewrite()">Save Rewrite</button>
    </div>
  </div>
</div>

<div class="modal-overlay" id="behaviorModal">
  <div class="modal">
    <h3>Change Expected Behavior</h3>
    <p style="font-size: 0.85rem; color: var(--text-muted);" id="behaviorPrompt"></p>
    <div style="display: flex; flex-direction: column; gap: 8px;">
      <label style="font-size: 0.78rem; text-transform: uppercase; color: var(--text-muted); font-weight: 600;">Note / Reason for Behavior Change</label>
      <input type="text" id="behaviorNote" placeholder="e.g. passage does not actually answer fact...">
    </div>
    <div class="modal-actions">
      <button class="btn btn-nav" onclick="closeModal('behaviorModal')">Cancel</button>
      <button class="btn btn-behavior" onclick="submitBehaviorChange()">Confirm Change</button>
    </div>
  </div>
</div>

<script>
let state = {
  questions: [],
  verdicts: {},
  stats: {},
  snapshot: '',
  filtered: [],
  currentIndex: 0,
  viewMode: 'card'
};

async function loadData() {
  try {
    const resp = await fetch('/api/data');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    state.questions = data.questions;
    state.verdicts = data.verdicts;
    state.stats = data.stats;
    state.snapshot = data.snapshot;
    updateStatsUI();
    applyFilters();
  } catch (err) {
    document.getElementById('progressText').innerHTML =
      `<span style="color: var(--accent-red)">Error loading data: ${escapeHtml(err.message)}</span>`;
    console.error("LoadData error:", err);
  }
}

function updateStatsUI() {
  const s = state.stats;
  document.getElementById('progressBar').style.width = s.pct_reviewed + '%';
  document.getElementById('progressText').textContent =
    `Progress: ${s.reviewed} / ${s.total} reviewed (${s.pct_reviewed}%) — ${s.unreviewed} remaining`;
  document.getElementById('snapshotText').textContent = 'Snapshot: ' + (state.snapshot || 'none');

  const badges = document.getElementById('statsBadges');
  badges.innerHTML = `
    <span class="badge-tag badge-green">Approved: ${s.counts.approve}</span>
    <span class="badge-tag badge-amber">Flagged: ${s.counts.flag}</span>
    <span class="badge-tag badge-blue">Rewritten: ${s.counts.rewrite}</span>
    <span class="badge-tag badge-purple">Behavior: ${s.counts.wrong_behavior}</span>
  `;
}

function applyFilters() {
  const split = document.getElementById('splitFilter').value;
  const status = document.getElementById('statusFilter').value;
  const kind = document.getElementById('kindFilter').value;
  const search = document.getElementById('searchInput').value.toLowerCase().trim();

  state.filtered = state.questions.filter(q => {
    if (split !== 'all' && q.split !== split) return false;
    if (kind !== 'all' && q.kind !== kind) return false;

    const v = state.verdicts[q.id];
    if (status === 'unreviewed' && v) return false;
    if (status === 'reviewed' && !v) return false;
    if (['approve', 'flag', 'rewrite', 'wrong_behavior'].includes(status) && (!v || v.verdict !== status)) return false;

    if (search) {
      const matchId = q.id.toLowerCase().includes(search);
      const matchQ = q.question.toLowerCase().includes(search);
      const matchSrc = (q.expected_sources || []).some(s => s.toLowerCase().includes(search));
      if (!matchId && !matchQ && !matchSrc) return false;
    }
    return true;
  });

  if (state.currentIndex >= state.filtered.length) {
    state.currentIndex = Math.max(0, state.filtered.length - 1);
  }

  render();
}

function render() {
  if (state.viewMode === 'card') {
    renderCard();
  } else {
    renderTable();
  }
}

function renderCard() {
  const card = document.getElementById('activeCard');
  const navCounter = document.getElementById('cardNavCounter');

  if (state.filtered.length === 0) {
    card.innerHTML = `<div style="text-align: center; padding: 40px; color: var(--text-muted);">
      <h3>No questions match the current filters.</h3>
      <p style="margin-top: 8px; font-size: 0.85rem;">Try selecting "All Items" or resetting the search filter.</p>
    </div>`;
    navCounter.textContent = '0 / 0';
    return;
  }

  const q = state.filtered[state.currentIndex];
  navCounter.textContent = `${state.currentIndex + 1} of ${state.filtered.length} (Total: ${state.questions.length})`;

  const v = state.verdicts[q.id];
  let verdictBanner = '';
  if (v) {
    const verdictTitles = {
      approve: 'APPROVED AS-IS',
      flag: 'FLAGGED WITH NOTE',
      rewrite: 'REWRITTEN',
      wrong_behavior: 'BEHAVIOR CHANGED'
    };
    verdictBanner = `
      <div class="verdict-banner banner-${v.verdict}">
        <span><strong>${verdictTitles[v.verdict] || v.verdict.toUpperCase()}:</strong> ${escapeHtml(v.note || 'No note added')}</span>
        <button class="btn btn-nav" style="padding: 2px 8px; font-size: 0.75rem;" onclick="resetVerdict('${q.id}')">Reset</button>
      </div>
    `;
  }

  let sourcesHtml = '';
  if (q.expected_sources && q.expected_sources.length > 0) {
    sourcesHtml = q.expected_sources.map(src => {
      const snip = (q.source_snippets && q.source_snippets[src]) || 'Snippet unavailable in snapshot';
      return `
        <div class="source-box">
          <div class="source-name">${escapeHtml(src)}</div>
          <div class="source-snippet">${escapeHtml(snip)}</div>
        </div>
      `;
    }).join('');
  } else {
    sourcesHtml = `<div class="source-box" style="color: var(--text-muted); font-style: italic;">No expected sources (Unanswerable / Refusal question)</div>`;
  }

  const isAnswer = (q.expected_behavior === 'answer');
  const behaviorBadge = isAnswer
    ? `<span class="badge-tag badge-green">Expected: ANSWER</span>`
    : `<span class="badge-tag badge-amber">Expected: REFUSE</span>`;

  card.innerHTML = `
    <div class="q-card-header">
      <div class="q-id-group">
        <span class="q-id">${q.id}</span>
        <span class="badge-tag badge-blue">${q.split.toUpperCase()}</span>
        <span class="badge-tag badge-gray">${q.kind}</span>
        ${behaviorBadge}
      </div>
      <span style="font-family: var(--font-mono); font-size: 0.75rem; color: var(--text-dim);">${escapeHtml(q.paraphrase_group || '')}</span>
    </div>

    ${verdictBanner}

    <div class="q-text">${escapeHtml(q.question)}</div>

    <div class="q-meta-grid">
      <div class="meta-item">
        <span class="meta-label">Evidence Tier</span>
        <span class="meta-val">${escapeHtml(q.evidence_tier || 'documentation')}</span>
      </div>
      <div class="meta-item">
        <span class="meta-label">Prior Status</span>
        <span class="meta-val">${escapeHtml(q.review_status || 'draft')}</span>
      </div>
      <div class="meta-item">
        <span class="meta-label">Label History</span>
        <span class="meta-val" style="font-size: 0.78rem;">${escapeHtml(q.label_change || 'None')}</span>
      </div>
    </div>

    <div class="sources-section">
      <div class="sources-title">
        <span>Expected Sources (${(q.expected_sources || []).length})</span>
        <span style="font-size: 0.72rem; color: var(--text-dim);">Pulled from frozen snapshot</span>
      </div>
      ${sourcesHtml}
    </div>

    <div class="actions-row">
      <button class="btn btn-approve" onclick="recordApprove()"><span class="kbd">A</span> Approve As-Is</button>
      <button class="btn btn-flag" onclick="openFlagModal()"><span class="kbd">F</span> Flag with Note</button>
      <button class="btn btn-rewrite" onclick="openRewriteModal()"><span class="kbd">R</span> Rewrite Question/Sources</button>
      <button class="btn btn-behavior" onclick="openBehaviorModal()"><span class="kbd">W</span> Wrong Behavior</button>
    </div>
  `;
}

function renderTable() {
  const tbody = document.getElementById('tableBody');
  tbody.innerHTML = state.filtered.map((q, idx) => {
    const v = state.verdicts[q.id];
    let vBadge = '<span class="badge-tag badge-gray">Unreviewed</span>';
    if (v) {
      const cls = v.verdict === 'approve' ? 'badge-green' : v.verdict === 'flag' ? 'badge-amber' : v.verdict === 'rewrite' ? 'badge-blue' : 'badge-purple';
      vBadge = `<span class="badge-tag ${cls}">${v.verdict}</span>`;
    }
    const behCls = q.expected_behavior === 'answer' ? 'badge-green' : 'badge-amber';
    return `
      <tr onclick="selectQuestionFromTable(${idx})">
        <td style="font-family: var(--font-mono); font-weight: 600; color: var(--accent-blue);">${q.id}</td>
        <td><span class="badge-tag badge-blue">${q.split}</span></td>
        <td><span class="badge-tag ${behCls}">${q.expected_behavior}</span></td>
        <td>${q.kind}</td>
        <td style="font-weight: 500;">${escapeHtml(q.question)}</td>
        <td>${vBadge}</td>
      </tr>
    `;
  }).join('');
}

function selectQuestionFromTable(idx) {
  state.currentIndex = idx;
  setViewMode('card');
}

function setViewMode(mode) {
  state.viewMode = mode;
  document.getElementById('btnCardView').classList.toggle('active', mode === 'card');
  document.getElementById('btnTableView').classList.toggle('active', mode === 'table');
  document.getElementById('cardView').style.display = mode === 'card' ? 'flex' : 'none';
  document.getElementById('tableView').style.display = mode === 'table' ? 'block' : 'none';
  render();
}

function prevQuestion() {
  if (state.currentIndex > 0) {
    state.currentIndex--;
    render();
  }
}

function nextQuestion() {
  if (state.currentIndex < state.filtered.length - 1) {
    state.currentIndex++;
    render();
  }
}

async function sendVerdict(verdict, note = '', editedFields = {}) {
  const q = state.filtered[state.currentIndex];
  if (!q) return;

  const resp = await fetch('/api/verdict', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      id: q.id,
      verdict: verdict,
      note: note,
      edited_fields: editedFields
    })
  });
  const data = await resp.json();
  if (data.ok) {
    state.verdicts[q.id] = data.entry;
    state.stats = data.stats;
    updateStatsUI();

    // Auto-advance if reviewing unreviewed items
    const statusVal = document.getElementById('statusFilter').value;
    if (statusVal === 'unreviewed') {
      applyFilters();
    } else {
      render();
      nextQuestion();
    }
  }
}

function recordApprove() {
  sendVerdict('approve', 'Approved by owner review');
}

function openFlagModal() {
  document.getElementById('flagNote').value = '';
  document.getElementById('flagModal').classList.add('active');
  document.getElementById('flagNote').focus();
}

function submitFlag() {
  const note = document.getElementById('flagNote').value;
  closeModal('flagModal');
  sendVerdict('flag', note);
}

function openRewriteModal() {
  const q = state.filtered[state.currentIndex];
  if (!q) return;
  document.getElementById('rewriteQuestion').value = q.question;
  document.getElementById('rewriteSources').value = (q.expected_sources || []).join('\n');
  document.getElementById('rewriteNote').value = '';
  document.getElementById('rewriteModal').classList.add('active');
  document.getElementById('rewriteQuestion').focus();
}

function submitRewrite() {
  const qText = document.getElementById('rewriteQuestion').value.trim();
  const srcs = document.getElementById('rewriteSources').value
    .split(/[\n,]/)
    .map(s => s.trim())
    .filter(Boolean);
  const note = document.getElementById('rewriteNote').value.trim();

  closeModal('rewriteModal');
  sendVerdict('rewrite', note, {
    question: qText,
    expected_sources: srcs
  });
}

function openBehaviorModal() {
  const q = state.filtered[state.currentIndex];
  if (!q) return;
  const current = q.expected_behavior || 'answer';
  const target = current === 'answer' ? 'REFUSE' : 'ANSWER';
  document.getElementById('behaviorPrompt').textContent =
    `Currently: "${current.toUpperCase()}". Toggle behavior to "${target}"?`;
  document.getElementById('behaviorNote').value = '';
  document.getElementById('behaviorModal').classList.add('active');
  document.getElementById('behaviorNote').focus();
}

function submitBehaviorChange() {
  const q = state.filtered[state.currentIndex];
  if (!q) return;
  const current = q.expected_behavior || 'answer';
  const newBehavior = current === 'answer' ? 'refuse' : 'answer';
  const note = document.getElementById('behaviorNote').value.trim();

  closeModal('behaviorModal');
  sendVerdict('wrong_behavior', note, {
    expected_behavior: newBehavior
  });
}

async function resetVerdict(qid) {
  const resp = await fetch('/api/delete-verdict', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: qid })
  });
  const data = await resp.json();
  if (data.ok) {
    delete state.verdicts[qid];
    state.stats = data.stats;
    updateStatsUI();
    applyFilters();
  }
}

function closeModal(id) {
  document.getElementById(id).classList.remove('active');
}

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// Global Keyboard Shortcuts
document.addEventListener('keydown', (e) => {
  if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) {
    if (e.key === 'Escape') {
      document.querySelectorAll('.modal-overlay').forEach(m => m.classList.remove('active'));
    }
    return;
  }

  if (e.key === 'a' || e.key === 'A') {
    e.preventDefault();
    recordApprove();
  } else if (e.key === 'f' || e.key === 'F') {
    e.preventDefault();
    openFlagModal();
  } else if (e.key === 'r' || e.key === 'R') {
    e.preventDefault();
    openRewriteModal();
  } else if (e.key === 'w' || e.key === 'W') {
    e.preventDefault();
    openBehaviorModal();
  } else if (e.key === 'j' || e.key === 'J' || e.key === 'ArrowLeft') {
    e.preventDefault();
    prevQuestion();
  } else if (e.key === 'k' || e.key === 'K' || e.key === 'ArrowRight') {
    e.preventDefault();
    nextQuestion();
  }
});

// Event listeners for filters
document.getElementById('splitFilter').addEventListener('change', applyFilters);
document.getElementById('statusFilter').addEventListener('change', applyFilters);
document.getElementById('kindFilter').addEventListener('change', applyFilters);
document.getElementById('searchInput').addEventListener('input', applyFilters);

// Initial Load
loadData();
</script>
</body>
</html>
"""


class ReviewRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Concise logging to stdout
        pass

    def send_json(self, status_code: int, data: Any):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/" or parsed.path == "/index.html":
            body = INDEX_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)

        elif parsed.path == "/api/data":
            payload = DATA_MGR.get_payload()
            self.send_json(200, payload)

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        content_len = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(content_len).decode("utf-8") if content_len > 0 else "{}"
        try:
            req_data = json.loads(raw_body)
        except json.JSONDecodeError:
            self.send_json(400, {"error": "Invalid JSON"})
            return

        if parsed.path == "/api/verdict":
            qid = req_data.get("id")
            verdict = req_data.get("verdict")
            note = req_data.get("note", "")
            edited_fields = req_data.get("edited_fields", {})

            if not qid or not verdict:
                self.send_json(400, {"error": "Missing id or verdict"})
                return

            entry = DATA_MGR.record_verdict(qid, verdict, note, edited_fields)
            payload = DATA_MGR.get_payload()
            self.send_json(200, {"ok": True, "entry": entry, "stats": payload["stats"]})

        elif parsed.path == "/api/delete-verdict":
            qid = req_data.get("id")
            if not qid:
                self.send_json(400, {"error": "Missing id"})
                return

            DATA_MGR.delete_verdict(qid)
            payload = DATA_MGR.get_payload()
            self.send_json(200, {"ok": True, "stats": payload["stats"]})

        else:
            self.send_response(404)
            self.end_headers()


def run_server(host: str = "127.0.0.1", port: int = 8765):
    # Enforce loopback security: reject non-loopback bindings
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(f"Security invariant error: Host must be loopback only (127.0.0.1), got {host}")

    server_address = (host, port)
    httpd = ThreadingHTTPServer(server_address, ReviewRequestHandler)
    print(f"\n=======================================================")
    print(f" QuantumFlex Athena Eval Set Owner Review Server")
    print(f" Loopback URL: http://{host}:{port}")
    print(f" Review persistence: {REVIEW_OUT_PATH}")
    print(f" Questions file:     {EVAL_SET_PATH}")
    print(f" Press Ctrl+C to stop the server.")
    print(f"=======================================================\n", flush=True)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping review server.")
        httpd.server_close()


def main():
    parser = argparse.ArgumentParser(description="Athena Eval Set Owner Review Server")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback host only (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port (default: 8765)")
    parser.add_argument("--reviewer", choices=["owner", "agent", "unattributed"], default="unattributed",
                        help='Recorded on every verdict. Only "owner" yields owner-reviewed labels.')
    args = parser.parse_args()

    DATA_MGR.reviewer = args.reviewer
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
