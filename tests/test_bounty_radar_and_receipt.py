"""Unit tests for scripts/bounty_radar.py and scripts/qf_verify_receipt.py."""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bounty_radar
import qf_verify_receipt


def test_scripts_contain_no_auto_push_or_pr_create_commands() -> None:
    """Verify read-only compliance: zero automated git push or gh pr create invocations."""
    for script_name in ("bounty_radar.py", "qf_verify_receipt.py"):
        script_path = REPO_ROOT / "scripts" / script_name
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.List):
                elems = [
                    e.value
                    for e in node.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)
                ]
                joined = " ".join(elems).lower()
                assert "git push" not in joined
                assert "gh pr create" not in joined
                assert "git commit" not in joined


def test_bounty_radar_uses_github_cli_only_no_direct_http_clients() -> None:
    """Verify discovery uses official `gh` CLI only and hits zero third-party web endpoints."""
    script_path = REPO_ROOT / "scripts" / "bounty_radar.py"
    source = script_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    banned_modules = {"urllib", "requests", "httpx", "aiohttp", "http"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                assert root_mod not in banned_modules, f"Disallowed HTTP import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_mod = node.module.split(".")[0]
            assert root_mod not in banned_modules, f"Disallowed HTTP import: {node.module}"

    assert "opire.dev" not in source.lower()
    assert "algora.io" not in source.lower()


def test_honeypot_repo_filter() -> None:
    assert bounty_radar.is_honeypot_repo("PhanKhoa95/oss-bot-trap-benchmark") is True
    assert bounty_radar.is_honeypot_repo("someone/py-honeypot-demo") is True
    assert bounty_radar.is_honeypot_repo("zhangjiayang6835-cyber/bounty-plaza") is True
    assert bounty_radar.is_honeypot_repo("IES-BoilerRoom/wgsl-transcendental-math-core") is True
    assert bounty_radar.is_honeypot_repo("Ikalus1988/MisakaNet") is True
    assert bounty_radar.is_honeypot_repo("pytest-dev/pytest") is False


def test_verify_issue_escrow_requires_authentic_bot_deposit() -> None:
    # Unverified / phantom bounty with no bot comments
    unverified = bounty_radar.verify_issue_escrow(
        "some-org/some-repo",
        1,
        issue_body="[Escrowed $450 USDC] Fix math",
        comments_payload=[{"user": {"login": "random-user"}, "body": "I can do this"}],
    )
    assert unverified["verified"] is False
    assert unverified["status"] == "UNVERIFIED_FUNDING"

    # Authenticated Algora bot deposit
    verified_algora = bounty_radar.verify_issue_escrow(
        "real-org/real-repo",
        42,
        issue_body="Bug description",
        comments_payload=[
            {
                "user": {"login": "algora-pbc[bot]", "type": "Bot"},
                "body": "/bounties/bnt_12345 has been funded with $250.00",
            }
        ],
    )
    # A bot comment is only a signal — never verification on its own (v3.6.5).
    assert verified_algora["verified"] is False
    assert verified_algora["bot_signal"] is True
    assert verified_algora["provider"] == "algora"
    assert verified_algora["amount"] == 250.0
    assert verified_algora["funding_id"] == "bnt_12345"
    assert verified_algora["status"] == "BOT_SIGNAL_UNCONFIRMED"


def test_generic_automation_bot_and_impersonation_rejected() -> None:
    for comment in (
        {"user": {"login": "github-actions[bot]", "type": "Bot"}, "body": "Funded $500 via polar"},
        {"user": {"login": "algora-pbc[bot]", "type": "User"}, "body": "/bounties/bnt_x $500"},
    ):
        verdict = bounty_radar.verify_issue_escrow("o/r", 1, comments_payload=[comment])
        assert verdict["bot_signal"] is False
        assert verdict["verified"] is False
        assert verdict["status"] == "UNVERIFIED_FUNDING"
    assert "github-actions[bot]" not in bounty_radar.VERIFIED_ESCROW_BOT_LOGINS


def test_org_blocklist_is_evidence_backed_and_configurable() -> None:
    assert set(bounty_radar.DEFAULT_HONEYPOT_ORG_EVIDENCE) == set(bounty_radar.KNOWN_HONEYPOT_ORGS)
    assert all(len(v) > 20 for v in bounty_radar.DEFAULT_HONEYPOT_ORG_EVIDENCE.values())
    repo = "IES-BoilerRoom/some-legit-project"
    assert bounty_radar.is_honeypot_repo(repo) is True
    assert bounty_radar.is_honeypot_repo(repo, blocked_orgs=set()) is False
    # Exact-repo blocklist still applies when org blocklist is disabled
    assert bounty_radar.is_honeypot_repo("zhangjiayang6835-cyber/bounty-plaza", blocked_orgs=set()) is True
    assert bounty_radar.is_honeypot_repo("evil/x", blocked_orgs={"evil"}) is True


def test_run_gh_search_builds_safe_exclude_repo_command() -> None:
    captured: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        captured.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    with mock.patch.object(bounty_radar.subprocess, "run", side_effect=fake_run):
        res = bounty_radar.run_gh_search(
            limit=25,
            label="💎 Bounty",
            sort="updated",
            exclude_repos=["Ikalus1988/MisakaNet", "bad/trap"],
        )

    assert res == []
    assert len(captured) == 1
    cmd = captured[0]
    assert "--label=💎 Bounty" in cmd
    assert "--sort=updated" in cmd
    assert "--limit=25" in cmd
    sep_idx = cmd.index("--")
    assert cmd[sep_idx + 1 :] == ["-repo:Ikalus1988/MisakaNet", "-repo:bad/trap"]


@pytest.mark.parametrize(
    "stderr_msg",
    [
        "HTTP 403: API rate limit exceeded for user",
        "HTTP 429: Too Many Requests (Retry-After: 60)",
        "You have exceeded a secondary rate limit. Please wait a few minutes.",
    ],
)
def test_run_gh_search_aborts_immediately_on_rate_limit(stderr_msg: str) -> None:
    call_count = 0

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal call_count
        call_count += 1
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=stderr_msg)

    with mock.patch.object(bounty_radar.subprocess, "run", side_effect=fake_run):
        with pytest.raises(bounty_radar.RateLimitError):
            bounty_radar.run_gh_search(limit=10)

    assert call_count == 1  # Never retries in a loop


def test_collect_candidates_aborts_immediately_on_graphql_rate_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gh_items = [
        {
            "number": 1,
            "title": "First repo hits rate limit",
            "url": "https://github.com/org/repo-one/issues/1",
            "repository": {"nameWithOwner": "org/repo-one"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 2,
            "title": "Second repo must NEVER be queried after rate limit",
            "url": "https://github.com/org/repo-two/issues/2",
            "repository": {"nameWithOwner": "org/repo-two"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
    ]

    queried_repos: list[str] = []

    def fake_graphql(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        owner = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("owner="))
        name = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("name="))
        queried_repos.append(f"{owner}/{name}")
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout=json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}),
            stderr="gh: HTTP 403 API rate limit exceeded (Retry-After: 120)",
        )

    with (
        mock.patch.object(bounty_radar, "run_gh_search", return_value=gh_items),
        mock.patch.object(bounty_radar.subprocess, "run", side_effect=fake_graphql),
        mock.patch.object(bounty_radar.time, "sleep"),
    ):
        rc = bounty_radar.main(["--limit", "10"])

    assert rc == 75
    assert queried_repos == ["org/repo-one"]  # Aborted immediately; repo-two never queried
    err = capsys.readouterr().err
    assert "Rate limit reached" in err
    assert "Retry-After: 120" in err


@pytest.mark.parametrize(
    "stderr_msg",
    [
        "To get started with GitHub CLI, please run:  gh auth login",
        "HTTP 401: Bad credentials (https://api.github.com/graphql)",
        "HTTP 403: Resource not accessible by personal access token",
        "You are not logged into any GitHub hosts.",
    ],
)
def test_auth_failure_distinct_from_rate_limit_and_aborts_exit_77(
    stderr_msg: str, capsys: pytest.CaptureFixture[str]
) -> None:
    call_count = 0

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal call_count
        call_count += 1
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=stderr_msg)

    with mock.patch.object(bounty_radar.subprocess, "run", side_effect=fake_run):
        rc = bounty_radar.main(["--limit", "10"])

    assert rc == 77
    assert call_count == 1  # Never retries
    err = capsys.readouterr().err
    assert "Authentication failure" in err
    assert "gh auth status" in err
    assert "Rate limit reached" not in err


def _graphql_repo_response(
    *,
    stars: int,
    entries: list[str],
    language: str = "Python",
    archived: bool = False,
) -> str:
    return json.dumps(
        {
            "data": {
                "repository": {
                    "stargazerCount": stars,
                    "isArchived": archived,
                    "isFork": False,
                    "primaryLanguage": {"name": language} if language else None,
                    "object": {"entries": [{"name": name} for name in entries]},
                }
            }
        }
    )


def test_collect_candidates_denoises_caches_caps_and_ranks() -> None:
    gh_items = [
        {
            "number": 10,
            "title": "Crowded issue",
            "url": "https://github.com/org/repo-a/issues/10",
            "repository": {"nameWithOwner": "org/repo-a"},
            "commentsCount": 5,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 11,
            "title": "Locked issue",
            "url": "https://github.com/org/repo-a/issues/11",
            "repository": {"nameWithOwner": "org/repo-a"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": True,
        },
        {
            "number": 12,
            "title": "Assigned issue",
            "url": "https://github.com/org/repo-a/issues/12",
            "repository": {"nameWithOwner": "org/repo-a"},
            "commentsCount": 0,
            "assignees": [{"login": "someone"}],
            "isLocked": False,
        },
        {
            "number": 13,
            "title": "Two-comment target",
            "url": "https://github.com/org/repo-a/issues/13",
            "repository": {"nameWithOwner": "org/repo-a"},
            "commentsCount": 2,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 14,
            "title": "Zero-comment target same repo",
            "url": "https://github.com/org/repo-a/issues/14",
            "repository": {"nameWithOwner": "org/repo-a"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            # Third issue in repo-a should be capped when max_per_repo=2
            "number": 140,
            "title": "Third issue in same repo capped",
            "url": "https://github.com/org/repo-a/issues/140",
            "repository": {"nameWithOwner": "org/repo-a"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 15,
            "title": "No test harness repo",
            "url": "https://github.com/org/no-tests/issues/15",
            "repository": {"nameWithOwner": "org/no-tests"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 16,
            "title": "Honeypot trap repo",
            "url": "https://github.com/bad/oss-bot-trap-benchmark/issues/16",
            "repository": {"nameWithOwner": "bad/oss-bot-trap-benchmark"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 17,
            "title": "Low-star toy repo",
            "url": "https://github.com/toy/tiny-repo/issues/17",
            "repository": {"nameWithOwner": "toy/tiny-repo"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 18,
            "title": "Non-Python primary language repo",
            "url": "https://github.com/ts/web-repo/issues/18",
            "repository": {"nameWithOwner": "ts/web-repo"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
        {
            "number": 99,
            "title": "Higher-star zero-comment repo",
            "url": "https://github.com/org/repo-b/issues/99",
            "repository": {"nameWithOwner": "org/repo-b"},
            "commentsCount": 0,
            "assignees": [],
            "isLocked": False,
        },
    ]

    queried_repos: list[str] = []

    def fake_subprocess_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        owner = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("owner="))
        name = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("name="))
        repo = f"{owner}/{name}"
        queried_repos.append(repo)

        if repo == "org/repo-a":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=_graphql_repo_response(stars=120, entries=["pyproject.toml", "CONTRIBUTING.md", "src"]), stderr=""
            )
        if repo == "org/repo-b":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=_graphql_repo_response(stars=450, entries=["tests", ".github"]), stderr=""
            )
        if repo == "toy/tiny-repo":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=_graphql_repo_response(stars=2, entries=["tests", "pyproject.toml"]), stderr=""
            )
        if repo == "ts/web-repo":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=_graphql_repo_response(stars=500, entries=["tests"], language="TypeScript"), stderr=""
            )
        return subprocess.CompletedProcess(
            cmd, 0, stdout=_graphql_repo_response(stars=90, entries=["README.md", "main.py"]), stderr=""
        )

    with (
        mock.patch.object(bounty_radar, "run_gh_search", return_value=gh_items),
        mock.patch.object(bounty_radar.subprocess, "run", side_effect=fake_subprocess_run),
    ):
        ranked = bounty_radar.collect_candidates(
            limit=30,
            max_comments=2,
            max_per_repo=2,
            min_stars=10,
            sleep_seconds=0.0,
        )

    # Honeypot repo must never even consume an API call
    assert "bad/oss-bot-trap-benchmark" not in queried_repos
    # repo-a must only be queried ONCE despite multiple issues
    assert queried_repos.count("org/repo-a") == 1
    assert len(ranked) == 3
    # Sorted by commentsCount asc, then stars desc
    assert ranked[0][1]["url"] == "https://github.com/org/repo-b/issues/99"
    assert ranked[1][1]["url"] == "https://github.com/org/repo-a/issues/14"
    assert ranked[2][1]["url"] == "https://github.com/org/repo-a/issues/13"


def test_qf_verify_receipt_template(capsys: pytest.CaptureFixture[str]) -> None:
    rc = qf_verify_receipt.main(["--template"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "### Verification Receipt (`qf-verify`)" in out
    assert "@rahshaun44-byte" in out
    assert "ASTGuard" in out


def test_qf_verify_receipt_sha256_and_ast_guard_fail_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "sample_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)

    (repo / "widget.py").write_text("class Widget:\n    def value(self):\n        return 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "widget.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

    # Empty diff should fail unless --allow-empty
    assert qf_verify_receipt.main(["--repo", str(repo)]) == 1
    capsys.readouterr()

    # Make a tracked change
    (repo / "widget.py").write_text("class Widget:\n    def value(self):\n        return 2\n", encoding="utf-8")
    head_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD^{commit}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip().lower()
    expected_diff = subprocess.run(
        ["git", "-C", str(repo), "diff", "--no-color", "--no-ext-diff", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.replace("\r\n", "\n")

    # Contaminated test file (redeclares Widget) must fail-closed
    bad_test = repo / "test_bad.py"
    bad_test.write_text("class Widget:\n    pass\n\ndef test_val():\n    assert Widget()\n", encoding="utf-8")
    rc_bad = qf_verify_receipt.main(
        ["--repo", str(repo), "--test-file", str(bad_test), "--target", "Widget"]
    )
    assert rc_bad == 1
    assert "TEST_ORACLE_CONTAMINATION" in capsys.readouterr().err

    # Clean test file must pass and emit deterministic commit-bound SHA-256 handle
    good_test = repo / "test_good.py"
    good_test.write_text("from widget import Widget\n\ndef test_val():\n    assert Widget().value() == 2\n", encoding="utf-8")
    # The digest binds the diff AND every untracked, non-ignored file (path + content hash),
    # since new test files are usually untracked.
    # The snapshot is the worktree (tracked change + untracked files). Its content digest is
    # recomputed here independently; the handle binds upstream commit + git tree + that digest.
    lines = "".join(
        f"file 644 {hashlib.sha256((repo / name).read_bytes()).hexdigest()} \"{name}\"\n"
        for name in sorted(["test_bad.py", "test_good.py", "widget.py"])
    )
    expected_snapshot = hashlib.sha256(b"qf-verify-snapshot/1\n" + lines.encode()).hexdigest()
    meta = qf_verify_receipt.compute_patch_sha256(repo)
    assert meta["snapshot_sha256"] == expected_snapshot
    assert meta["upstream_commit"] == head_sha
    assert expected_diff  # the tracked change is part of the snapshot
    expected_sha = qf_verify_receipt.binding_digest(head_sha, str(meta["tree"]), expected_snapshot)
    rc_good = qf_verify_receipt.main(
        [
            "--repo",
            str(repo),
            "--expected-commit",
            head_sha,
            "--test-file",
            str(good_test),
            "--target",
            "Widget",
            "--test-cmd",
            f"{sys.executable} -m pytest -q -p no:cacheprovider test_good.py",
            "--human-reviewed",
        ]
    )
    assert rc_good == 0
    receipt = capsys.readouterr().out
    assert f"qf-verify:{expected_sha[:16]}" in receipt
    assert f"sha256:{expected_sha}" in receipt
    assert f"upstream `{head_sha}`" in receipt
    assert "Diff manually inspected and verified prior to submission" in receipt
    # Test Status comes from the run qf-verify executed, not from a supplied summary
    assert "**Test Status:** `PASS`" in receipt
    assert "`1` passed, `0` failed" in receipt
    assert "**Test Evidence:** command" in receipt


def test_qf_verify_receipt_binds_upstream_commit_sha_and_rejects_revision_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Regression test: verification receipts MUST be bound to the exact 40-char upstream
    commit SHA and rejected fail-closed if verified or generated against a different
    repository revision (even when the working-tree diff is identical).
    """
    repo = tmp_path / "upstream_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)

    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "calc.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "commit-1"], check=True)
    commit_1 = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip().lower()

    # Apply fix diff on commit_1 and mint receipt
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    meta_c1 = qf_verify_receipt.compute_patch_sha256(repo)
    assert meta_c1["upstream_commit"] == commit_1

    assert qf_verify_receipt.main(["--repo", str(repo), "--expected-commit", commit_1]) == 0
    receipt_c1_text = capsys.readouterr().out
    receipt_c1_file = tmp_path / "receipt_c1.md"
    receipt_c1_file.write_text(receipt_c1_text, encoding="utf-8")

    # Verification against exact same commit_1 must pass
    assert qf_verify_receipt.main(["--repo", str(repo), "--verify-receipt", str(receipt_c1_file)]) == 0
    assert "VERIFIED:" in capsys.readouterr().out

    # Advance repository to a different upstream commit (commit_2) and re-apply identical patch diff
    subprocess.run(["git", "-C", str(repo), "checkout", "--", "calc.py"], check=True)
    (repo / "README.md").write_text("upstream advance\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "commit-2"], check=True)
    commit_2 = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip().lower()
    assert commit_2 != commit_1

    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    meta_c2 = qf_verify_receipt.compute_patch_sha256(repo)
    assert meta_c2["upstream_commit"] == commit_2
    assert meta_c2["diff_sha256"] == meta_c1["diff_sha256"]
    # Cryptographic handle MUST differ across revisions despite identical diff bytes
    assert meta_c2["sha256"] != meta_c1["sha256"]
    assert meta_c2["handle"] != meta_c1["handle"]

    # Receipt minted against commit_1 MUST be rejected on commit_2
    rc_verify_mismatch = qf_verify_receipt.main(
        ["--repo", str(repo), "--verify-receipt", str(receipt_c1_file)]
    )
    assert rc_verify_mismatch == 1
    assert "UPSTREAM_COMMIT_MISMATCH" in capsys.readouterr().err

    # Generation with stale --expected-commit commit_1 MUST fail-closed on commit_2
    rc_gen_mismatch = qf_verify_receipt.main(["--repo", str(repo), "--expected-commit", commit_1])
    assert rc_gen_mismatch == 1
    assert "UPSTREAM_COMMIT_MISMATCH" in capsys.readouterr().err

    # Short/non-40-char --expected-commit MUST also fail-closed
    rc_short = qf_verify_receipt.main(["--repo", str(repo), "--expected-commit", commit_2[:7]])
    assert rc_short == 1
    assert "UPSTREAM_COMMIT_MISMATCH" in capsys.readouterr().err

    # Legacy receipt missing exact 40-char upstream commit binding MUST fail-closed
    legacy_receipt = tmp_path / "legacy_receipt.md"
    legacy_receipt.write_text(
        f"- **Patch Handle:** `{meta_c2['handle']}` (`sha256:{meta_c2['sha256']}` | base `{commit_2[:7]}`)\n",
        encoding="utf-8",
    )
    rc_legacy = qf_verify_receipt.main(["--repo", str(repo), "--verify-receipt", str(legacy_receipt)])
    assert rc_legacy == 1
    assert "MISSING_UPSTREAM_COMMIT" in capsys.readouterr().err

    # Valid receipt on commit_2 fails if the working-tree diff subsequently changes
    assert qf_verify_receipt.main(["--repo", str(repo), "--expected-commit", commit_2]) == 0
    receipt_c2_file = tmp_path / "receipt_c2.md"
    receipt_c2_file.write_text(capsys.readouterr().out, encoding="utf-8")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    rc_diff_drift = qf_verify_receipt.main(["--repo", str(repo), "--verify-receipt", str(receipt_c2_file)])
    assert rc_diff_drift == 1
    assert "PATCH_DIGEST_MISMATCH" in capsys.readouterr().err
