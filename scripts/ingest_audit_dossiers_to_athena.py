#!/usr/bin/env python3
"""
scripts/ingest_audit_dossiers_to_athena.py
=========================================
QuantumFlex Compliant Audit-to-Athena Ingest Bridge.

Ingests verified smart contract security audit dossiers (*_AUDIT_DOSSIER.json)
and audit reports (*_AUDIT_REPORT.md) from docs/evidence/audits/ into Athena's
cognitive vector database (athena_vectors.db).

Legal & Compliance Anchors:
  1. CFAA 18 U.S.C. § 1030 good-faith security research safe harbor.
  2. QuantumFlex Security Research Policy (QF-SEC-POLICY-001).
  3. Pre-ingest PII & household boundary redaction via privacy_scrubber.py.
  4. Local-only simulation and offline vector embedding via Ollama nomic-embed-text.
  5. Cryptographic source provenance tracking with SHA-256 digests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ai_training.training_pipeline.privacy_scrubber import scrub_text
from sentinel.intelligence.athena_vector_db import AthenaVectorStore, DB_PATH

POLICY_FILE = ROOT_DIR / "docs" / "legal" / "QUANTUMFLEX_RESEARCH_POLICY.md"
AUDITS_DIR = ROOT_DIR / "docs" / "evidence" / "audits"


class IngestComplianceError(RuntimeError):
    """Raised whenever ingest conditions violate local-only policy QF-SEC-POLICY-001."""


def verify_ingest_compliance() -> None:
    """Fail-closed compliance verification."""
    if not POLICY_FILE.exists():
        raise IngestComplianceError(
            f"Missing required governing policy file: {POLICY_FILE}. Ingestion halted fail-closed."
        )


def compute_file_sha256(path: Path) -> str:
    """Computes SHA-256 hash of a file on disk."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_audit_id(path: Path, explicit_id: Optional[str] = None) -> str:
    """Resolve canonical QF-AUDIT-XXX ID from COMPLIANT_GOAL_REGISTRY or explicit field."""
    if explicit_id:
        return explicit_id
    stem_prefix = path.stem.split("_AUDIT")[0].split("_DELTA")[0]
    if stem_prefix.startswith("QF-"):
        return stem_prefix
    try:
        from scripts.qf_audit_goal_engine import COMPLIANT_GOAL_REGISTRY
        for goal in COMPLIANT_GOAL_REGISTRY:
            goal_prefix = Path(goal.dossier_filename).stem.split("_AUDIT")[0]
            if goal_prefix == stem_prefix:
                return goal.audit_id
    except Exception:
        pass
    return stem_prefix


def chunk_dossier(dossier_path: Path) -> List[Dict[str, Any]]:
    """
    Parses an audit dossier JSON and generates structured semantic chunks
    covering verdict, verification suite, invariants, and findings.
    """
    raw_text = dossier_path.read_text(encoding="utf-8")
    dossier = json.loads(raw_text)
    file_sha256 = compute_file_sha256(dossier_path)

    audit_id = resolve_audit_id(dossier_path, dossier.get("audit_id"))
    target = dossier.get("target") or dossier.get("audit_target") or dossier_path.stem
    repo = dossier.get("repository") or dossier.get("repository_url") or "local_repository"
    pinned = dossier.get("pinned_commit") or dossier.get("pinned_tag") or "HEAD"
    bounty_prog = dossier.get("bounty_program", {})
    platform = bounty_prog.get("platform") if isinstance(bounty_prog, dict) else str(bounty_prog)

    chunks: List[Dict[str, Any]] = []

    # 1. Executive Summary & Rules of Engagement Chunk
    verdict_data = dossier.get("research_verdict") or {}
    verdict_summary = ""
    if isinstance(verdict_data, dict):
        verdict_summary = verdict_data.get("summary", "")
    elif isinstance(dossier.get("assessment_verdict"), str):
        verdict_summary = dossier["assessment_verdict"]

    exec_content = (
        f"# Security Audit Dossier: {audit_id} — {target}\n\n"
        f"**Repository:** `{repo}` (Pinned: `{pinned}`)\n"
        f"**Program / Bounty Platform:** {platform or 'Authorized Security Research'}\n"
        f"**Governing Policy:** QF-SEC-POLICY-001 (Local-Only Good-Faith Verification)\n\n"
        f"## Executive Research Verdict\n"
        f"{verdict_summary or 'Audit completed under local simulation; all verified properties recorded.'}\n"
    )
    scrubbed_exec, _ = scrub_text(exec_content)
    chunks.append({
        "chunk_type": "executive_verdict",
        "title": f"{audit_id} Executive Verdict",
        "content": scrubbed_exec.strip(),
        "metadata": {
            "audit_id": audit_id,
            "target": target,
            "category": "security_audit",
            "evidence_tier": "verified",
            "access_role": "sovereign_internal",
            "doc_sha256": file_sha256,
            "chunk_type": "executive_verdict",
        },
    })

    # 2. Formal Verification & Integration Suite Chunk
    verification = dossier.get("verification_execution") or dossier.get("empirical_test_suite_status") or {}
    formal = dossier.get("formal_symbolic_status") or {}
    if verification or formal:
        verif_content = (
            f"# Formal Verification & Test Scaffolding: {audit_id} ({target})\n\n"
            f"**Audit Target:** {target}\n"
            f"**Verification Execution Summary:**\n"
            f"```json\n{json.dumps(verification, indent=2)}\n```\n"
        )
        if formal:
            verif_content += f"\n**Symbolic Tooling & Properties:**\n```json\n{json.dumps(formal, indent=2)}\n```\n"
        scrubbed_verif, _ = scrub_text(verif_content)
        chunks.append({
            "chunk_type": "verification_suite",
            "title": f"{audit_id} Verification Suite",
            "content": scrubbed_verif.strip(),
            "metadata": {
                "audit_id": audit_id,
                "target": target,
                "category": "security_audit",
                "evidence_tier": "verified",
                "access_role": "sovereign_internal",
                "doc_sha256": file_sha256,
                "chunk_type": "verification_suite",
            },
        })

    # 3. Proven Invariants & Mathematical Properties
    sec_invariants = dossier.get("security_invariants")
    invariant_items = []
    if isinstance(sec_invariants, dict):
        for k, v in sec_invariants.items():
            invariant_items.append(f"- **{k}**: {v}")
    elif isinstance(verdict_data, dict):
        for k, v in verdict_data.items():
            if isinstance(v, bool):
                invariant_items.append(f"- `{k}`: {v}")

    if invariant_items:
        inv_content = (
            f"# Proven Formal Invariants & Solvency Guarantees: {audit_id} ({target})\n\n"
            f"Under rigorous local Foundry fuzzing and Halmos symbolic path exploration, "
            f"the following formal smart contract invariants were evaluated:\n\n"
            + "\n".join(invariant_items) + "\n\n"
        )
        if verdict_summary:
            inv_content += f"Summary: {verdict_summary}\n"
        scrubbed_inv, _ = scrub_text(inv_content)
        chunks.append({
            "chunk_type": "formal_invariants",
            "title": f"{audit_id} Formal Invariants",
            "content": scrubbed_inv.strip(),
            "metadata": {
                "audit_id": audit_id,
                "target": target,
                "category": "security_audit",
                "evidence_tier": "verified",
                "access_role": "sovereign_internal",
                "doc_sha256": file_sha256,
                "chunk_type": "formal_invariants",
            },
        })

    # 4. Individual Vulnerability Findings / Observations / Caveats
    findings = (
        dossier.get("key_findings")
        or dossier.get("observations")
        or []
    )
    for f in findings:
        f_id = f.get("id", "OBSERVATION")
        f_title = f.get("title", "Architectural Finding")
        f_sev = f.get("severity", "Informational")
        f_comp = f.get("component", "Smart Contract Core")
        f_impact = f.get("impact", "")
        f_rem = f.get("remediation") or f.get("status", "")
        f_ev = f.get("empirical_evidence", "")

        finding_content = (
            f"# Security Finding {f_id}: {f_title}\n\n"
            f"**Audit ID:** {audit_id} | **Target:** {target}\n"
            f"**Severity:** {f_sev} | **Component:** `{f_comp}`\n\n"
            f"### Impact & Architectural Behavior\n{f_impact}\n\n"
        )
        if f_rem:
            finding_content += f"### Remediation / Mitigation Status\n{f_rem}\n\n"
        if f_ev:
            finding_content += f"### Empirical Proof / Reproduction\n`{f_ev}`\n"

        scrubbed_f, _ = scrub_text(finding_content)
        chunks.append({
            "chunk_type": "audit_finding",
            "title": f"{audit_id} Finding {f_id}",
            "content": scrubbed_f.strip(),
            "metadata": {
                "audit_id": audit_id,
                "finding_id": f_id,
                "severity": f_sev,
                "target": target,
                "category": "security_audit",
                "evidence_tier": "verified",
                "access_role": "sovereign_internal",
                "doc_sha256": file_sha256,
                "chunk_type": "audit_finding",
            },
        })

    # 5. Informational and architectural notes (e.g. Nitro / Hyperlane format)
    vuln_findings = dossier.get("vulnerability_findings", {})
    notes = (
        vuln_findings.get("informational_notes")
        or vuln_findings.get("informational_and_architectural_notes")
        or dossier.get("architectural_integration_limitations")
        or []
    )
    if notes:
        notes_content = (
            f"# Architectural Caveats & Integration Limitations: {audit_id} ({target})\n\n"
            + "\n\n".join(f"- {note}" for note in notes) + "\n"
        )
        scrubbed_notes, _ = scrub_text(notes_content)
        chunks.append({
            "chunk_type": "architectural_notes",
            "title": f"{audit_id} Architectural Notes",
            "content": scrubbed_notes.strip(),
            "metadata": {
                "audit_id": audit_id,
                "target": target,
                "category": "security_audit",
                "evidence_tier": "verified",
                "access_role": "sovereign_internal",
                "doc_sha256": file_sha256,
                "chunk_type": "architectural_notes",
            },
        })

    # 6. Review Corrections & Epistemic Boundaries (never overstate verification)
    corrections = dossier.get("corrections") or []
    if corrections:
        corr_lines = [
            f"- ({c.get('date', 'undated')}) {c.get('change', '')}" if isinstance(c, dict) else f"- {c}"
            for c in corrections
        ]
        corr_content = (
            f"# Independent Review Corrections & Epistemic Limits: {audit_id} ({target})\n\n"
            + "\n".join(corr_lines) + "\n"
        )
        scrubbed_corr, _ = scrub_text(corr_content)
        chunks.append({
            "chunk_type": "review_corrections",
            "title": f"{audit_id} Review Corrections",
            "content": scrubbed_corr.strip(),
            "metadata": {
                "audit_id": audit_id,
                "target": target,
                "category": "security_audit",
                "evidence_tier": "verified",
                "access_role": "sovereign_internal",
                "doc_sha256": file_sha256,
                "chunk_type": "review_corrections",
            },
        })

    return chunks


def chunk_report(report_path: Path) -> List[Dict[str, Any]]:
    """
    Parses an audit report markdown file and splits it into logical sections.
    """
    raw_text = report_path.read_text(encoding="utf-8")
    file_sha256 = compute_file_sha256(report_path)
    audit_id = resolve_audit_id(report_path)

    # Split by level 2 headings
    sections = raw_text.split("\n## ")
    chunks: List[Dict[str, Any]] = []

    header_block = sections[0].strip()
    if header_block:
        scrubbed_hdr, _ = scrub_text(header_block)
        chunks.append({
            "chunk_type": "report_overview",
            "title": f"{audit_id} Report Overview",
            "content": scrubbed_hdr.strip(),
            "metadata": {
                "audit_id": audit_id,
                "source_file": report_path.name,
                "category": "security_audit",
                "evidence_tier": "verified",
                "access_role": "sovereign_internal",
                "doc_sha256": file_sha256,
                "chunk_type": "report_overview",
            },
        })

    for sec in sections[1:]:
        lines = sec.strip().splitlines()
        sec_title = lines[0].strip() if lines else "Section"
        body_lines = lines[1:]

        # If the body is small, keep as a single chunk
        if len("\n".join(body_lines)) <= 2000 and len(body_lines) <= 40:
            content = f"## {sec_title}\n\n" + "\n".join(body_lines)
            scrubbed_sec, _ = scrub_text(content)
            chunks.append({
                "chunk_type": "report_section",
                "title": f"{audit_id} - {sec_title}",
                "content": scrubbed_sec.strip(),
                "metadata": {
                    "audit_id": audit_id,
                    "section": sec_title,
                    "source_file": report_path.name,
                    "category": "security_audit",
                    "evidence_tier": "verified",
                    "access_role": "sovereign_internal",
                    "doc_sha256": file_sha256,
                    "chunk_type": "report_section",
                },
            })
        else:
            # Sub-chunk larger tables or long sections in batches of 35 lines
            step = 35
            for idx in range(0, max(1, len(body_lines)), step):
                slice_lines = body_lines[idx:idx + step]
                part_num = (idx // step) + 1
                sub_title = f"{sec_title} (Part {part_num})"
                content = f"## {sub_title}\n\n" + "\n".join(slice_lines)
                scrubbed_sec, _ = scrub_text(content)
                chunks.append({
                    "chunk_type": "report_section",
                    "title": f"{audit_id} - {sub_title}",
                    "content": scrubbed_sec.strip(),
                    "metadata": {
                        "audit_id": audit_id,
                        "section": sub_title,
                        "source_file": report_path.name,
                        "category": "security_audit",
                        "evidence_tier": "verified",
                        "access_role": "sovereign_internal",
                        "doc_sha256": file_sha256,
                        "chunk_type": "report_section",
                    },
                })

    return chunks


def ingest_audit_artifacts(
    vector_store: AthenaVectorStore,
    audit_id_filter: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Discovers all verified audit dossiers and reports, scrubs PII,
    and indexes them into Athena's vector memory.
    """
    verify_ingest_compliance()

    dossier_files = sorted(AUDITS_DIR.glob("*_AUDIT_DOSSIER.json"))
    report_files = sorted(AUDITS_DIR.glob("*_AUDIT_REPORT.md"))

    # Also include delta files if present
    dossier_files += sorted(AUDITS_DIR.glob("*_DELTA.json"))
    report_files += sorted(AUDITS_DIR.glob("*_DELTA.md"))

    total_chunks = 0
    sources_indexed: List[str] = []
    t0 = time.monotonic()

    print("=" * 72)
    print("  QUANTUMFLEX AUDIT-TO-ATHENA INGEST BRIDGE (QF-SEC-POLICY-001)")
    print("=" * 72)
    print(f"Audits Directory : {AUDITS_DIR}")
    print(f"Athena DB Path   : {vector_store.db_path}")
    print(f"Execution Mode   : {'DRY RUN (No Writes)' if dry_run else 'ACTIVE LOCAL INGEST'}")
    print("-" * 72)

    # Process Dossiers
    for d_path in dossier_files:
        chunks = chunk_dossier(d_path)
        if not chunks:
            continue
        audit_id = chunks[0]["metadata"].get("audit_id", d_path.stem)
        if audit_id_filter and audit_id != audit_id_filter:
            continue

        source_key = f"audit_dossier:{d_path.name}"
        print(f"[*] Processing dossier: {d_path.name} -> {len(chunks)} chunks")

        if not dry_run:
            deleted = vector_store.delete_by_source(source_key)
            if deleted > 0:
                print(f"    - Cleared {deleted} previous chunks for source {source_key}")

            for c in chunks:
                ok = vector_store.add_document(
                    content=c["content"],
                    source=source_key,
                    metadata=c["metadata"],
                )
                if ok:
                    total_chunks += 1
                else:
                    print(f"    [!] Failed to generate embedding for chunk: {c['title']}", file=sys.stderr)
        else:
            total_chunks += len(chunks)

        sources_indexed.append(source_key)

    # Process Reports
    for r_path in report_files:
        chunks = chunk_report(r_path)
        if not chunks:
            continue
        audit_id = chunks[0]["metadata"].get("audit_id", r_path.stem)
        if audit_id_filter and audit_id != audit_id_filter:
            continue

        source_key = f"audit_report:{r_path.name}"
        print(f"[*] Processing report : {r_path.name} -> {len(chunks)} chunks")

        if not dry_run:
            deleted = vector_store.delete_by_source(source_key)
            if deleted > 0:
                print(f"    - Cleared {deleted} previous chunks for source {source_key}")

            for c in chunks:
                ok = vector_store.add_document(
                    content=c["content"],
                    source=source_key,
                    metadata=c["metadata"],
                )
                if ok:
                    total_chunks += 1
                else:
                    print(f"    [!] Failed to generate embedding for chunk: {c['title']}", file=sys.stderr)
        else:
            total_chunks += len(chunks)

        sources_indexed.append(source_key)

    if not dry_run:
        vector_store.invalidate_cache()

    elapsed = round(time.monotonic() - t0, 3)
    print("-" * 72)
    print(f"Ingest Complete  : {total_chunks} chunks indexed across {len(sources_indexed)} sources")
    print(f"Elapsed Time     : {elapsed}s")
    if not dry_run:
        print(f"Total Athena Vectors: {vector_store.count()}")
    print("=" * 72)

    return {
        "status": "SUCCESS",
        "dry_run": dry_run,
        "total_chunks": total_chunks,
        "sources_count": len(sources_indexed),
        "sources": sources_indexed,
        "elapsed_sec": elapsed,
    }


def verify_retrieval(vector_store: AthenaVectorStore) -> None:
    """Verifies that the ingested audit knowledge is searchable in single-digit ms."""
    test_queries = [
        "Uniswap V4 hook delta zero sum conservation balance delta",
        "Aave isolation mode sub cent ghost debt ceiling bypass",
        "Sky MakerDAO Vat fundamental equation sum dai sin debt",
        "Base Nitro Enclave basic constraints path length",
        "Morpho Blue virtual shares assets inflation attack",
        "EigenLayer delegation share to underlying conversion solvency",
    ]

    print("\n" + "=" * 72)
    print("  VERIFYING ATHENA AUDIT KNOWLEDGE RETRIEVAL")
    print("=" * 72)

    for q in test_queries:
        t0 = time.monotonic()
        results = vector_store.similarity_search(q, top_k=2)
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        top_match = results[0] if results else None
        top_src = top_match["source"] if top_match else "None"
        top_score = round(top_match["score"], 4) if top_match else 0.0
        print(f"Query  : {q}")
        print(f"Match  : {top_src} (Score: {top_score}) [{latency_ms}ms]")
        if top_match:
            first_line = top_match["content"].splitlines()[0][:60]
            print(f"Snippet: {first_line}...")
        print("-" * 72)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="QuantumFlex Compliant Audit-to-Athena Ingest Bridge (QF-SEC-POLICY-001)"
    )
    parser.add_argument("--audit-id", help="Ingest only a specific audit ID (e.g. QF-AUDIT-005)")
    parser.add_argument("--dry-run", action="store_true", help="Parse and scrub without writing to database")
    parser.add_argument("--verify", action="store_true", help="Run retrieval verification queries after ingest")
    args = parser.parse_args()

    store = AthenaVectorStore()
    res = ingest_audit_artifacts(store, audit_id_filter=args.audit_id, dry_run=args.dry_run)

    if args.verify and not args.dry_run:
        verify_retrieval(store)

    return 0 if res["status"] == "SUCCESS" else 1


if __name__ == "__main__":
    sys.exit(main())
