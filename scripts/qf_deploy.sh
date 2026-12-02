#!/usr/bin/env bash
# ==============================================================================
# QuantumFlex Unified OPA-Gated Deploy & Rollback Wrapper (qf_deploy.sh)
# ==============================================================================
# Single entrypoint for CI (CircleCI Smart Deployments) and local host deploys.
# Enforces fail-closed OPA admission checks, private-path isolation, and
# SHA-256 hash-chained deploy/rollback audit logging.
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
AUDIT_LOG="${QF_DEPLOY_AUDIT_LOG:-${REPO_ROOT}/logs/qf_deploy_audit.jsonl}"
STATE_FILE="${QF_DEPLOY_STATE_FILE:-${REPO_ROOT}/logs/qf_deploy_state.json}"
PYTHON_BIN="${QF_PYTHON_BIN:-}"

if [[ -z "${PYTHON_BIN}" ]]; then
    if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
        PYTHON_BIN="${REPO_ROOT}/.venv/bin/python"
    elif [[ -x "${REPO_ROOT}/venv/bin/python3" ]]; then
        PYTHON_BIN="${REPO_ROOT}/venv/bin/python3"
    else
        PYTHON_BIN="$(command -v python3)"
    fi
fi

usage() {
    cat <<'EOF'
Usage:
  scripts/qf_deploy.sh verify [--ci] [--require-opa] [--full-host-audit]
  scripts/qf_deploy.sh deploy <version> [--env <env>] [--component <name>] [--ci] [--dry-run] [--require-opa] [--notify]
  scripts/qf_deploy.sh rollback <target-version> [--from <current-version>] [--reason <reason>] [--env <env>] [--component <name>] [--ci] [--dry-run] [--require-opa] [--notify]
  scripts/qf_deploy.sh status

Environment overrides:
  QF_DEPLOY_AUDIT_LOG   Path to hash-chained JSONL audit log (default: logs/qf_deploy_audit.jsonl)
  QF_DEPLOY_STATE_FILE  Path to active release state JSON (default: logs/qf_deploy_state.json)
  QF_PYTHON_BIN         Python interpreter override
EOF
}

validate_version() {
    local v="$1"
    if [[ -z "${v}" ]] || [[ ! "${v}" =~ ^[A-Za-z0-9._+-]+$ ]]; then
        echo "[FAIL] Invalid version identifier: '${v}'" >&2
        exit 2
    fi
}

run_opa_gate() {
    local require_opa="$1"
    local policies_dir="${REPO_ROOT}/sentinel/policies"

    if ! command -v opa >/dev/null 2>&1; then
        if [[ "${require_opa}" == "1" ]]; then
            echo "[FAIL] OPA binary not found on PATH (--require-opa set)." >&2
            exit 1
        fi
        echo "[WARN] opa binary not found on PATH; skipping live Rego evaluation (use --require-opa to fail closed)."
        return 0
    fi

    echo "[1/3] Running OPA policy test suite (${policies_dir})..."
    opa test "${policies_dir}" >/dev/null
    echo "  [PASS] opa test sentinel/policies/"

    echo "[2/3] Verifying antigravity_gate loopback & deny-by-default invariants..."
    local allow_ok deny_ok
    allow_ok="$(opa eval -d "${policies_dir}/antigravity_gate.rego" -I 'data.quantumflex.antigravity_gate.allow' <<'JSON' | "${PYTHON_BIN}" -c "import json,sys; d=json.load(sys.stdin); print(d['result'][0]['expressions'][0]['value'])"
{"headers":{"Mcp-Method":"tools/list"},"body":{"method":"tools/list"},"sandbox":{"git_readonly":true,"vscode_readonly":true,"network_egress":"127.0.0.1"}}
JSON
)"
    if [[ "${allow_ok}" != "True" ]]; then
        echo "[FAIL] antigravity_gate rejected valid loopback sandbox probe (got: ${allow_ok})." >&2
        exit 1
    fi

    deny_ok="$(opa eval -d "${policies_dir}/antigravity_gate.rego" -I 'data.quantumflex.antigravity_gate.allow' <<'JSON' | "${PYTHON_BIN}" -c "import json,sys; d=json.load(sys.stdin); print(d['result'][0]['expressions'][0]['value'])"
{"headers":{"Mcp-Method":"tools/list"},"body":{"method":"tools/list"},"sandbox":{"git_readonly":true,"vscode_readonly":true,"network_egress":"0.0.0.0"}}
JSON
)"
    if [[ "${deny_ok}" != "False" ]]; then
        echo "[FAIL] antigravity_gate FAILED TO DENY external egress probe (got: ${deny_ok})." >&2
        exit 1
    fi
    echo "  [PASS] antigravity_gate allow/deny invariants verified"
}

run_verify() {
    local is_ci="$1"
    local require_opa="$2"
    local full_host_audit="$3"

    run_opa_gate "${require_opa}"

    echo "[3/3] Checking private path isolation..."
    if [[ -f "${REPO_ROOT}/scripts/check_private_paths_untracked.sh" ]]; then
        bash "${REPO_ROOT}/scripts/check_private_paths_untracked.sh" >/dev/null
        echo "  [PASS] Private paths remain untracked"
    else
        echo "  [WARN] scripts/check_private_paths_untracked.sh not found; skipping"
    fi

    if [[ "${is_ci}" != "1" ]] && [[ "${full_host_audit}" == "1" ]]; then
        if [[ -x "${REPO_ROOT}/scripts/audit_deployed_permissions.sh" ]]; then
            echo "[+] Running host permissions & loopback auditor..."
            bash "${REPO_ROOT}/scripts/audit_deployed_permissions.sh"
        fi
    fi

    echo "[PASS] Pre-deploy verification gate passed."
}

record_audit_and_state() {
    local action="$1"
    local component="$2"
    local env_name="$3"
    local target_version="$4"
    local from_version="$5"
    local reason="$6"
    local mode="$7"

    mkdir -p "$(dirname "${AUDIT_LOG}")" "$(dirname "${STATE_FILE}")"
    local git_sha
    git_sha="$(git -C "${REPO_ROOT}" rev-parse --short HEAD 2>/dev/null || echo "unknown")"

    "${PYTHON_BIN}" - "${AUDIT_LOG}" "${STATE_FILE}" "${action}" "${component}" "${env_name}" "${target_version}" "${from_version}" "${reason}" "${mode}" "${git_sha}" <<'PY'
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

(
    audit_path_s,
    state_path_s,
    action,
    component,
    env_name,
    target_version,
    from_version,
    reason,
    mode,
    git_sha,
) = sys.argv[1:]

audit_path = Path(audit_path_s)
state_path = Path(state_path_s)

prev_hash = "0" * 64
if audit_path.exists():
    lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if lines:
        last = json.loads(lines[-1])
        prev_hash = last.get("entry_hash", prev_hash)

prev_state = {}
if state_path.exists():
    try:
        prev_state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        prev_state = {}

if not from_version:
    from_version = prev_state.get("current_version", "")

payload = {
    "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "action": action,
    "component": component,
    "environment": env_name,
    "target_version": target_version,
    "from_version": from_version,
    "reason": reason,
    "mode": mode,
    "git_sha": git_sha,
    "prev_hash": prev_hash,
}
canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
payload["entry_hash"] = hashlib.sha256(canonical).hexdigest()

with audit_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n")
os.chmod(audit_path, 0o600)

if mode != "dry-run":
    state = {
        "component": component,
        "environment": env_name,
        "current_version": target_version,
        "previous_version": from_version,
        "last_action": action,
        "updated_at": payload["timestamp"],
        "entry_hash": payload["entry_hash"],
    }
    state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(state_path, 0o600)

print(f"[AUDIT] {action.upper()} recorded: {component}@{target_version} ({env_name}, mode={mode}, hash={payload['entry_hash'][:12]})")
PY
}

send_telegram_notice() {
    local message="$1"
    if [[ -n "${TELEGRAM_BOT_TOKEN:-}" ]] && [[ -n "${TELEGRAM_CHAT_ID:-}" ]]; then
        curl -fsS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
            --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
            --data-urlencode "text=${message}" \
            --data-urlencode "disable_web_page_preview=true" \
            >/dev/null || echo "[WARN] Telegram notification failed (non-fatal)."
        return 0
    fi
    if [[ -f "${REPO_ROOT}/scripts/qf_opportunity_watch.py" ]]; then
        "${PYTHON_BIN}" - "${REPO_ROOT}/scripts" "${message}" <<'PY' || echo "[WARN] Local Telegram notification failed (non-fatal)."
import sys
sys.path.insert(0, sys.argv[1])
import qf_opportunity_watch as w
w.send_telegram(sys.argv[2])
PY
    fi
}

cmd_status() {
    "${PYTHON_BIN}" - "${AUDIT_LOG}" "${STATE_FILE}" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

audit_path = Path(sys.argv[1])
state_path = Path(sys.argv[2])

if state_path.exists():
    state = json.loads(state_path.read_text(encoding="utf-8"))
    print("Active Release State:")
    print(json.dumps(state, indent=2, sort_keys=True))
else:
    print("Active Release State: (none recorded yet)")

if not audit_path.exists():
    print("Audit Log: (empty)")
    sys.exit(0)

lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
expected_prev = "0" * 64
for idx, ln in enumerate(lines, start=1):
    rec = json.loads(ln)
    if rec.get("prev_hash") != expected_prev:
        sys.exit(f"[FAIL] Audit chain broken at entry #{idx}: prev_hash mismatch")
    entry_hash = rec.pop("entry_hash", None)
    recomputed = hashlib.sha256(json.dumps(rec, separators=(",", ":"), sort_keys=True).encode("utf-8")).hexdigest()
    if entry_hash != recomputed:
        sys.exit(f"[FAIL] Audit chain tampered at entry #{idx}: entry_hash mismatch")
    expected_prev = entry_hash

print(f"Audit Log: {len(lines)} entries verified (SHA-256 chain intact, head={expected_prev[:12]})")
PY
}

main() {
    if [[ $# -lt 1 ]]; then
        usage
        exit 2
    fi

    local cmd="$1"
    shift

    local env_name="production"
    local component="mycelium"
    local from_version=""
    local reason=""
    local is_ci="0"
    local dry_run="0"
    local require_opa="0"
    local full_host_audit="0"
    local notify="0"
    local version=""

    case "${cmd}" in
        verify)
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --ci) is_ci="1"; shift ;;
                    --require-opa) require_opa="1"; shift ;;
                    --full-host-audit) full_host_audit="1"; shift ;;
                    -h|--help) usage; exit 0 ;;
                    *) echo "[FAIL] Unknown option: $1" >&2; exit 2 ;;
                esac
            done
            run_verify "${is_ci}" "${require_opa}" "${full_host_audit}"
            ;;
        deploy)
            if [[ $# -lt 1 ]]; then
                echo "[FAIL] deploy requires <version>" >&2
                usage
                exit 2
            fi
            version="$1"
            shift
            validate_version "${version}"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --env) env_name="$2"; shift 2 ;;
                    --component) component="$2"; shift 2 ;;
                    --ci) is_ci="1"; shift ;;
                    --dry-run) dry_run="1"; shift ;;
                    --require-opa) require_opa="1"; shift ;;
                    --full-host-audit) full_host_audit="1"; shift ;;
                    --notify) notify="1"; shift ;;
                    -h|--help) usage; exit 0 ;;
                    *) echo "[FAIL] Unknown option: $1" >&2; exit 2 ;;
                esac
            done
            run_verify "${is_ci}" "${require_opa}" "${full_host_audit}"
            local mode="local"
            [[ "${is_ci}" == "1" ]] && mode="ci"
            [[ "${dry_run}" == "1" ]] && mode="dry-run"
            record_audit_and_state "deploy" "${component}" "${env_name}" "${version}" "" "" "${mode}"
            if [[ "${notify}" == "1" ]]; then
                send_telegram_notice "✅ QuantumFlex Deploy (${mode}): ${component}@${version} -> ${env_name}"
            fi
            ;;
        rollback)
            if [[ $# -lt 1 ]]; then
                echo "[FAIL] rollback requires <target-version>" >&2
                usage
                exit 2
            fi
            version="$1"
            shift
            validate_version "${version}"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --from) from_version="$2"; shift 2 ;;
                    --reason) reason="$2"; shift 2 ;;
                    --env) env_name="$2"; shift 2 ;;
                    --component) component="$2"; shift 2 ;;
                    --ci) is_ci="1"; shift ;;
                    --dry-run) dry_run="1"; shift ;;
                    --require-opa) require_opa="1"; shift ;;
                    --notify) notify="1"; shift ;;
                    -h|--help) usage; exit 0 ;;
                    *) echo "[FAIL] Unknown option: $1" >&2; exit 2 ;;
                esac
            done
            run_verify "${is_ci}" "${require_opa}" "0"
            local mode="local"
            [[ "${is_ci}" == "1" ]] && mode="ci"
            [[ "${dry_run}" == "1" ]] && mode="dry-run"
            record_audit_and_state "rollback" "${component}" "${env_name}" "${version}" "${from_version}" "${reason}" "${mode}"
            if [[ "${notify}" == "1" ]]; then
                send_telegram_notice "⏪ QuantumFlex Rollback (${mode}): ${component} ${from_version:-prev} -> ${version} (${env_name}, reason=${reason:-manual})"
            fi
            ;;
        status)
            cmd_status
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo "[FAIL] Unknown command: ${cmd}" >&2
            usage
            exit 2
            ;;
    esac
}

main "$@"
