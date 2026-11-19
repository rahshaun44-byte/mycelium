#!/usr/bin/env bash
# Isolation guard for sovereign/private paths (removed from git in f913aa0, NLnet public-tree isolation).
# Fails if any file under a private path is tracked or staged, or if .gitignore stops ignoring it.
# The rest of mcp_layer/ stays selectively un-ignored (6b08f68); only the paths below are private.
# Run from the repository root. Read-only.
set -euo pipefail

PRIVATE_PATHS=(
  "mcp_layer/qf_bot/"
  "modelfiles/"
  "models/"
)

fail=0
for p in "${PRIVATE_PATHS[@]}"; do
  tracked=$(git ls-files --cached -- "$p")
  if [ -n "$tracked" ]; then
    echo "ISOLATION VIOLATION: private path '$p' has tracked/staged files:"
    echo "$tracked" | sed 's/^/    /'
    fail=1
  fi
  if ! git check-ignore -q --no-index -- "${p}__qf_isolation_probe__"; then
    echo "ISOLATION VIOLATION: .gitignore no longer ignores private path '$p'"
    fail=1
  fi
done

if [ "$fail" -ne 0 ]; then
  echo "HARD STOP: private (sovereign plane) paths must stay out of git. See docs/QF_PROD_RESEAL_02_PROPOSAL.md."
  exit 1
fi
echo "Private path isolation OK (${#PRIVATE_PATHS[@]} paths untracked and ignored)."
