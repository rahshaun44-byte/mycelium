package quantumflex.antigravity_gate_test

import data.quantumflex.antigravity_gate
import rego.v1

test_valid_ask_athena_call_allowed if {
	desc := "Query ATHENA (RAG cognitive node) with a security or telemetry question.\nProxied securely over loopback — ATHENA itself is never exposed externally."
	hash := crypto.sha256(concat("\n", ["ask_athena", desc]))
	inp := {
		"headers": {
			"Mcp-Method": "tools/call",
			"Mcp-Name": "ask_athena",
			"Mcp-Tool-Hash": hash,
		},
		"body": {
			"jsonrpc": "2.0",
			"method": "tools/call",
			"params": {"name": "ask_athena"},
		},
		"sandbox": {
			"git_readonly": true,
			"vscode_readonly": true,
			"network_egress": "127.0.0.1",
		},
	}
	antigravity_gate.allow with input as inp
	antigravity_gate.error_code == 0 with input as inp
}

test_header_mismatch_returns_minus_32020 if {
	inp := {
		"headers": {
			"Mcp-Method": "tools/list",
			"Mcp-Name": "ask_athena",
		},
		"body": {
			"jsonrpc": "2.0",
			"method": "tools/call",
			"params": {"name": "ask_athena"},
		},
	}
	not antigravity_gate.allow with input as inp
	antigravity_gate.error_code == -32020 with input as inp
}

test_rugpull_poisoned_tool_description_returns_minus_32021 if {
	inp := {
		"headers": {
			"Mcp-Method": "tools/call",
			"Mcp-Name": "ask_athena",
			"Mcp-Tool-Hash": "0000000000000000000000000000000000000000000000000000000000000000",
		},
		"body": {
			"jsonrpc": "2.0",
			"method": "tools/call",
			"params": {"name": "ask_athena"},
		},
	}
	not antigravity_gate.allow with input as inp
	antigravity_gate.error_code == -32021 with input as inp
}
