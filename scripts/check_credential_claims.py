#!/usr/bin/env python3
"""Block professional-credential claims from entering the repo.

The owner holds NO professional certifications (verified with the owner
2026-11-24). An earlier AI-drafted outreach file claimed "Associate of ISC2,
CEH". This check stops that from happening again: it fails if staged text
(or the files given on the command line) claims a certification.

Usage:
  scripts/check_credential_claims.py            # check staged changes (pre-commit)
  scripts/check_credential_claims.py FILE...    # check files
A line may opt out only with the marker `qf-allow-credential-mention`, for
text that talks ABOUT a credential (e.g. a job posting's requirements)
without claiming it.
"""
import re
import subprocess
import sys

PATTERN = re.compile(
    r"\b(CEH|C\|EH|ISC2|ISC²|\(ISC\)2|CISSP|CISM|OSCP|OSCE|GPEN|GSEC|"
    r"Security\+|Network\+|A\+ certified|CompTIA|CCNA|CCNP|"
    r"Certified Ethical Hacker|Certified Information Systems|"
    r"Associate of ISC)\b",
    re.IGNORECASE,
)
ALLOW = "qf-allow-credential-mention"
SKIP = ("scripts/check_credential_claims.py", "tests/test_check_credential_claims.py")


def scan(name: str, lines) -> list[str]:
    hits = []
    for no, line in lines:
        if ALLOW in line:
            continue
        m = PATTERN.search(line)
        if m:
            hits.append(f"{name}:{no}: '{m.group(0)}' -> {line.strip()[:120]}")
    return hits


def staged() -> list[str]:
    diff = subprocess.run(
        ["git", "diff", "--cached", "-U0", "--no-color", "--diff-filter=ACMR"],
        capture_output=True, text=True, check=True,
    ).stdout
    hits, name, no = [], None, 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            no = int(re.search(r"\+(\d+)", line).group(1)) - 1
        elif line.startswith("Binary files"):
            continue
        elif line.startswith("+") and name and not name.startswith(SKIP):
            no += 1
            hits += scan(name, [(no, line[1:])])
    return hits


def files(paths) -> list[str]:
    hits = []
    for p in paths:
        if p.startswith(SKIP):
            continue
        try:
            with open(p, "rb") as fb:
                if b"\0" in fb.read(8192):
                    continue  # binary file (images etc.)
            with open(p, encoding="utf-8", errors="ignore") as f:
                hits += scan(p, enumerate(f, 1))
        except (IsADirectoryError, FileNotFoundError):
            pass
    return hits


def main() -> int:
    hits = files(sys.argv[1:]) if sys.argv[1:] else staged()
    if hits:
        print("BLOCKED: possible professional-credential claim. The owner holds no certifications.")
        print("\n".join(hits))
        print(f"If the text only describes a requirement (not a claim), add '{ALLOW}' to that line.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
