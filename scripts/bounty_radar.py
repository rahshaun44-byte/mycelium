#!/usr/bin/env python3
"""
scripts/bounty_radar.py — Compliant Read-Only Python Bounty Finder (GitHub API Only)

Discovery uses ONLY the official authenticated `gh` CLI:
- 1 paginated `gh search issues` query per run.
- 1 cached `gh api graphql` readiness query per unique candidate repo with polite
  `>= 1.5s` pacing (well inside GitHub primary & secondary rate limits).
- Zero third-party web endpoints or HTML scraping.
- Immediate fail-fast exit on any HTTP 403 / 429 / Retry-After / rate-limit signal
  (never retries in a loop).
- Zero automated `git push`, `gh pr create`, or repository write/mutation operations.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections.abc import Collection
from typing import Any

TEST_HARNESS_MARKERS = frozenset(
    {"tests", "test", "pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"}
)
HONEYPOT_REPO_MARKERS = ("bot-trap", "honeypot", "spam-trap", "ai-trap")

# Exact repository matches for known bounty farms / bot traps / synthetic mirrors
KNOWN_HONEYPOT_REPOS = frozenset(
    {
        "zhangjiayang6835-cyber/bounty-plaza",
        "phankhoa95/oss-bot-trap-benchmark",
        "ikalus1988/misakanet",
    }
)

# Entire organizations / owners excluded from bounty discovery
DEFAULT_HONEYPOT_ORG_EVIDENCE: dict[str, str] = {
    "ies-boilerroom": "Blocked org: unverified honeypot / non-paying bounty pattern",
    "zhangjiayang6835-cyber": "Blocked org: unverified honeypot / non-paying bounty pattern",
}

KNOWN_HONEYPOT_ORGS = frozenset(DEFAULT_HONEYPOT_ORG_EVIDENCE)

# Known legitimate bounty funding bot app accounts
VERIFIED_ESCROW_BOT_LOGINS = frozenset(
    {
        "algora-pbc[bot]",
        "algora[bot]",
        "polar-sh[bot]",
        "polar[bot]",
        "opire[bot]",
        "opire-dev[bot]",
    }
)

EXPLICIT_RATE_LIMIT_RE = re.compile(
    r"(?:\bhttp\s*429\b|\b429\b|rate\s*limit|secondary\s+rate|retry-after|abuse\s+detection)",
    re.IGNORECASE,
)
AUTH_ERROR_RE = re.compile(
    r"(?:\bhttp\s*401\b|\b401\b|not\s+logged\s+into|gh\s+auth\s+login|bad\s+credentials|"
    r"authentication\s+(?:failed|required)|requires\s+authentication|"
    r"token\s+(?:expired|invalid|revoked)|resource\s+not\s+accessible|"
    r"insufficient\s+(?:scope|permission)|saml\s+enforcement)",
    re.IGNORECASE,
)
HTTP_403_RE = re.compile(r"(?:\bhttp\s*403\b|\b403\b)", re.IGNORECASE)
RETRY_AFTER_RE = re.compile(r"retry-after\s*[:=]\s*([^\s,;]+)", re.IGNORECASE)

REPO_READINESS_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    stargazerCount
    isArchived
    isFork
    primaryLanguage { name }
    object(expression: "HEAD:") {
      ... on Tree {
        entries { name }
      }
    }
  }
}
""".strip()


class RateLimitError(RuntimeError):
    """Raised on any GitHub 403 / 429 / Retry-After / rate-limit signal to abort immediately."""


class AuthError(RuntimeError):
    """Raised on any GitHub 401 / auth / credential / scope failure to abort immediately."""


def _abort_if_fatal_gh_error(stderr: str, payload: Any = None) -> None:
    """
    Inspects gh CLI stderr and GraphQL payload errors, distinguishing authentication
    failures (AuthError) from rate-limit signals (RateLimitError). Both abort immediately.
    """
    err_text = (stderr or "").strip()
    if err_text:
        if EXPLICIT_RATE_LIMIT_RE.search(err_text):
            retry_match = RETRY_AFTER_RE.search(err_text)
            retry_hint = f" (Retry-After: {retry_match.group(1)})" if retry_match else ""
            raise RateLimitError(f"GitHub rate-limit signal detected{retry_hint}: {err_text}")
        if AUTH_ERROR_RE.search(err_text):
            raise AuthError(f"GitHub authentication/permission failure: {err_text}")
        if HTTP_403_RE.search(err_text):
            raise RateLimitError(f"GitHub HTTP 403 response (treating as rate-limit abort): {err_text}")

    if isinstance(payload, dict):
        errors = payload.get("errors")
        if isinstance(errors, list):
            for err in errors:
                if not isinstance(err, dict):
                    continue
                err_type = str(err.get("type", "")).upper()
                err_msg = str(err.get("message", ""))
                if err_type == "RATE_LIMITED" or EXPLICIT_RATE_LIMIT_RE.search(err_msg):
                    raise RateLimitError(
                        f"GitHub GraphQL rate-limit error ({err_type or 'RATE_LIMITED'}): {err_msg}"
                    )
                if err_type in {"UNAUTHORIZED", "FORBIDDEN"} or AUTH_ERROR_RE.search(err_msg):
                    raise AuthError(
                        f"GitHub GraphQL authentication/permission error ({err_type or 'AUTH'}): {err_msg}"
                    )
                if HTTP_403_RE.search(err_msg):
                    raise RateLimitError(f"GitHub GraphQL HTTP 403 error: {err_msg}")


def is_honeypot_repo(
    repo_full_name: str,
    *,
    blocked_orgs: Collection[str] | None = None,
) -> bool:
    """Returns True if the repo matches exact known honeypots, orgs, or pattern markers.

    blocked_orgs=None uses KNOWN_HONEYPOT_ORGS; an empty collection disables the
    org blocklist while the exact-repo list and name markers still apply.
    """
    lowered = repo_full_name.strip().lower()
    if lowered in KNOWN_HONEYPOT_REPOS:
        return True
    orgs = KNOWN_HONEYPOT_ORGS if blocked_orgs is None else blocked_orgs
    if "/" in lowered:
        owner = lowered.split("/", 1)[0]
        if owner in {o.lower() for o in orgs}:
            return True
    return any(marker in lowered for marker in HONEYPOT_REPO_MARKERS)


def verify_issue_escrow(
    repo_full_name: str,
    issue_number: int,
    issue_body: str = "",
    comments_payload: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Mandatory Escrow Verification Gate:
    Inspects issue body and issue comments for genuine, authenticated escrow bot signals
    (Algora, Polar, Opire) with explicit funding amounts and verifiable identifiers.
    Returns a dict with 'verified' (bool), 'provider', 'amount', 'funding_id', and 'status'.
    """
    verdict: dict[str, Any] = {
        "verified": False,
        "bot_signal": False,
        "provider": None,
        "amount": None,
        "funding_id": None,
        "status": "UNVERIFIED_FUNDING",
        "reason": "No authenticated escrow deposit detected",
    }

    # Inspect issue comments for verified bot deposits
    if comments_payload:
        for c in comments_payload:
            author = c.get("author") or {}
            if not author.get("login"):
                author = c.get("user") or {}
            user_login = str(author.get("login", "")).strip().lower()
            account_type = str(author.get("type") or author.get("__typename") or "")
            if not user_login or account_type != "Bot":
                continue
            if user_login not in VERIFIED_ESCROW_BOT_LOGINS:
                continue

            body = str(c.get("body", ""))
            # Algora bot pattern: /bounties/ | funded $X | reward: $X
            if "algora" in user_login:
                amt_match = re.search(r"\$(\d+(?:\.\d{2})?)\b", body)
                bounty_id_match = re.search(r"bounties/([a-zA-Z0-9_\-]+)", body)
                verdict.update(
                    verified=False,
                    bot_signal=True,
                    provider="algora",
                    amount=float(amt_match.group(1)) if amt_match else None,
                    funding_id=bounty_id_match.group(1) if bounty_id_match else None,
                    status="BOT_SIGNAL_UNCONFIRMED",
                    reason="Algora bot confirmed deposit",
                )
                return verdict

            # Polar bot pattern: polar.sh | pledged $X
            if "polar" in user_login:
                amt_match = re.search(r"\$(\d+(?:\.\d{2})?)\b", body)
                verdict.update(
                    verified=False,
                    bot_signal=True,
                    provider="polar",
                    amount=float(amt_match.group(1)) if amt_match else None,
                    funding_id=None,
                    status="BOT_SIGNAL_UNCONFIRMED",
                    reason="Polar bot confirmed pledge/deposit",
                )
                return verdict

            # Opire bot pattern: bounty of $X
            if "opire" in user_login:
                amt_match = re.search(r"\$(\d+(?:\.\d{2})?)\b", body)
                verdict.update(
                    verified=False,
                    bot_signal=True,
                    provider="opire",
                    amount=float(amt_match.group(1)) if amt_match else None,
                    funding_id=None,
                    status="BOT_SIGNAL_UNCONFIRMED",
                    reason="Opire bot confirmed reward",
                )
                return verdict

    return verdict


def run_gh_search(
    limit: int = 30,
    label: str = "bounty",
    sort: str = "created",
    exclude_repos: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Uses authenticated `gh` CLI as the sole discovery source (1 paginated query)."""
    cmd = [
        "gh", "search", "issues",
        "--state=open",
        "--language=python",
        f"--label={label}",
        f"--sort={sort}",
        "--order=desc",
        f"--limit={limit}",
        "--json",
        "number,title,url,repository,commentsCount,createdAt,labels,assignees,isLocked",
    ]
    if exclude_repos:
        # Place `--` before `-repo:` qualifiers so cobra treats them as search query terms
        query_terms = [f"-repo:{repo.strip()}" for repo in exclude_repos if repo.strip()]
        if query_terms:
            cmd.append("--")
            cmd.extend(query_terms)

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        _abort_if_fatal_gh_error(proc.stderr)
        print(f"[!] gh CLI error: {proc.stderr.strip()}", file=sys.stderr)
        return []
    try:
        parsed = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError as exc:
        print(f"[!] Failed to parse gh JSON output: {exc}", file=sys.stderr)
        return []
    return parsed if isinstance(parsed, list) else []


def check_repo_readiness(
    repo_full_name: str,
    sleep_seconds: float = 1.5,
    cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Checks test harness, CONTRIBUTING file, star count, archived status, and
    primary language in ONE lightweight `gh api graphql` call per unique repo.
    Immediately raises RateLimitError on any 403/429/Retry-After/RATE_LIMITED response.
    """
    if cache is not None and repo_full_name in cache:
        return cache[repo_full_name]

    default_fail: dict[str, Any] = {
        "has_tests": False,
        "has_contributing": False,
        "has_dot_github": False,
        "stars": 0,
        "is_archived": False,
        "is_fork": False,
        "primary_language": "",
    }

    if "/" not in repo_full_name:
        return default_fail

    owner, name = repo_full_name.split("/", 1)
    if sleep_seconds > 0:
        time.sleep(sleep_seconds)  # Polite pacing to stay well under secondary limits

    cmd = [
        "gh", "api", "graphql",
        "-f", f"owner={owner}",
        "-f", f"name={name}",
        "-f", f"query={REPO_READINESS_QUERY}",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)

    payload: Any = None
    if proc.stdout:
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            payload = None

    _abort_if_fatal_gh_error(proc.stderr, payload=payload)

    if proc.returncode != 0 or not isinstance(payload, dict):
        result = default_fail
    else:
        repo_data = (payload.get("data") or {}).get("repository") or {}
        if not repo_data:
            result = default_fail
        else:
            entries = ((repo_data.get("object") or {}).get("entries")) or []
            files = {
                str(entry.get("name", "")).strip().lower()
                for entry in entries
                if isinstance(entry, dict) and entry.get("name")
            }
            primary_lang = str((repo_data.get("primaryLanguage") or {}).get("name") or "")
            result = {
                "has_tests": bool(files & TEST_HARNESS_MARKERS),
                "has_contributing": any(f.startswith("contributing") for f in files),
                "has_dot_github": ".github" in files,
                "stars": int(repo_data.get("stargazerCount") or 0),
                "is_archived": bool(repo_data.get("isArchived", False)),
                "is_fork": bool(repo_data.get("isFork", False)),
                "primary_language": primary_lang,
            }

    if cache is not None:
        cache[repo_full_name] = result
    return result


def collect_candidates(
    limit: int = 30,
    max_comments: int = 2,
    max_per_repo: int = 2,
    min_stars: int = 10,
    sleep_seconds: float = 1.5,
    label: str = "bounty",
    sort: str = "created",
    exclude_repos: list[str] | None = None,
) -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
    """Collects, denoises, checks readiness, and ranks clean Python bounty targets."""
    excluded_norm = {r.strip().lower() for r in (exclude_repos or []) if r.strip()}
    raw_items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for item in run_gh_search(
        limit=limit,
        label=label,
        sort=sort,
        exclude_repos=exclude_repos,
    ):
        url = str(item.get("url", "")).strip()
        if url and url not in seen_urls:
            seen_urls.add(url)
            raw_items.append(dict(item))

    repo_cache: dict[str, dict[str, Any]] = {}
    repo_selected_counts: dict[str, int] = {}
    ranked: list[tuple[int, dict[str, Any], dict[str, Any]]] = []

    for item in raw_items:
        if item.get("isLocked"):
            continue
        if item.get("assignees"):
            continue
        comments = int(item.get("commentsCount", 99))
        if comments > max_comments:  # Skip crowded/claimed threads
            continue
        repo = str((item.get("repository") or {}).get("nameWithOwner", "")).strip()
        if not repo or repo.lower() in excluded_norm or is_honeypot_repo(repo):
            continue
        if max_per_repo > 0 and repo_selected_counts.get(repo, 0) >= max_per_repo:
            continue

        meta = check_repo_readiness(repo, sleep_seconds=sleep_seconds, cache=repo_cache)
        if meta["is_archived"] or not meta["has_tests"]:
            continue
        if meta["stars"] < min_stars:
            continue
        if meta["primary_language"] and meta["primary_language"].lower() != "python":
            continue

        repo_selected_counts[repo] = repo_selected_counts.get(repo, 0) + 1
        ranked.append((comments, item, meta))

    ranked.sort(
        key=lambda entry: (
            entry[0],
            -int(entry[2].get("stars", 0)),
            str((entry[1].get("repository") or {}).get("nameWithOwner", "")),
            int(entry[1].get("number", 0)),
        )
    )
    return ranked


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="QuantumFlex Compliant Read-Only Python Bounty Radar (GitHub API Only)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=30,
        help="Max issues in the single GitHub search query (default: 30)",
    )
    parser.add_argument(
        "--label",
        default="bounty",
        help='GitHub issue label to query (default: "bounty"; e.g. "💎 Bounty" for Algora)',
    )
    parser.add_argument(
        "--sort",
        choices=("created", "updated"),
        default="created",
        help="GitHub issue sort order (default: created)",
    )
    parser.add_argument(
        "--exclude-repo",
        action="append",
        default=[],
        help="Exclude noisy owner/repo server-side via -repo: qualifier (repeatable)",
    )
    parser.add_argument(
        "--max-comments",
        type=int,
        default=2,
        help="Max comments to consider an issue uncrowded (default: 2)",
    )
    parser.add_argument(
        "--max-per-repo",
        type=int,
        default=2,
        help="Cap issues per repository to prevent single-repo flooding (default: 2)",
    )
    parser.add_argument(
        "--min-stars",
        type=int,
        default=10,
        help="Minimum GitHub stars to filter out spam/bot-trap repos (default: 10)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="Max ranked targets to print (default: 10)",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=1.5,
        help="Polite sleep in seconds between uncached GitHub API calls (min: 1.5, default: 1.5)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit ranked targets as machine-readable JSON",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    polite_sleep = max(1.5, float(args.sleep))

    if not args.json_output:
        print("=== QuantumFlex Compliant Bounty Radar (GitHub API Only · Read-Only) ===\n")

    try:
        ranked = collect_candidates(
            limit=max(1, min(args.limit, 100)),
            max_comments=max(0, args.max_comments),
            max_per_repo=max(0, args.max_per_repo),
            min_stars=max(0, args.min_stars),
            sleep_seconds=polite_sleep,
            label=args.label,
            sort=args.sort,
            exclude_repos=args.exclude_repo,
        )
    except AuthError as exc:
        print(
            f"[!] Authentication failure (aborting immediately; run `gh auth status` or `gh auth login`) — {exc}",
            file=sys.stderr,
        )
        return 77
    except RateLimitError as exc:
        print(f"[!] Rate limit reached (aborting immediately; not retrying) — {exc}", file=sys.stderr)
        return 75

    if args.json_output:
        payload = [
            {
                "repo": item["repository"]["nameWithOwner"],
                "stars": meta["stars"],
                "language": meta["primary_language"],
                "number": item["number"],
                "title": item["title"],
                "comments": comments,
                "has_tests": meta["has_tests"],
                "has_contributing": meta["has_contributing"],
                "has_dot_github": meta.get("has_dot_github", False),
                "url": item["url"],
            }
            for comments, item, meta in ranked[: max(1, args.top)]
        ]
        print(json.dumps(payload, indent=2))
        return 0

    if not ranked:
        print(
            "No low-competition Python bounties with test suites matched right now.\n"
            "Tip: verify `gh auth status` is active, or try `--min-stars 0 --limit 50`."
        )
        return 0

    shown = ranked[: max(1, args.top)]
    print(f"Found {len(ranked)} clean, uncrowded Python targets with test harnesses (showing top {len(shown)}):\n")
    for idx, (comments, item, meta) in enumerate(shown, start=1):
        repo = item["repository"]["nameWithOwner"]
        if meta["has_contributing"]:
            contrib_note = "Check CONTRIBUTING"
        elif meta.get("has_dot_github"):
            contrib_note = "Check .github/CONTRIBUTING.md"
        else:
            contrib_note = "Standard PR"

        print(f"{idx}. [{repo}#{item['number']}] {item['title']}")
        print(
            f"   Stars: {meta['stars']} | Comments: {comments} | Policy: {contrib_note}"
        )
        print(f"   URL: {item['url']}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
