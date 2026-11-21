package quantumflex.antigravity_gate

import rego.v1

default allow := false

default error_code := 0

# Pinned canonical SHA-256 hashes of tool descriptions: sha256("<tool_name>\n<description>")
pinned_tool_hashes := {
	"ask_athena": crypto.sha256("ask_athena\nQuery ATHENA (RAG cognitive node) with a security or telemetry question.\nProxied securely over loopback — ATHENA itself is never exposed externally."),
	"system_status": crypto.sha256("system_status\nRead-only status probe for MCP agents."),
	"ping": crypto.sha256("ping\nDeterministic liveness echo."),
	"list_services": crypto.sha256("list_services\nList status, process IDs, and port states for all Quantum Flex services."),
	"scientific_inquiry": crypto.sha256("scientific_inquiry\nExecute targeted or cross-domain scientific inquiry in Athena across 10 knowledge domains."),
	"synthesize_hypothesis": crypto.sha256("synthesize_hypothesis\nSynthesize testable scientific hypotheses with mathematical formulation and falsification criteria."),
	"explore_research_frontiers": crypto.sha256("explore_research_frontiers\nExplore interdisciplinary scientific frontiers, bottlenecks, and experimental protocols."),
	"dashboard_snapshot": crypto.sha256("dashboard_snapshot\nFetch live telemetry, Euclidean Drive score (D), RAM/CPU load, and integrity state from AMARA Dashboard."),
}

# 1. Envoy Agentic Stack Layer 8/9 Header-to-Body Parity (-32020 HeaderMismatch)
mcp_method_matches if {
	is_string(input.headers["Mcp-Method"])
	is_string(input.body.method)
	trim_space(input.headers["Mcp-Method"]) == trim_space(input.body.method)
}

mcp_name_matches if {
	input.body.method == "tools/list"
	not input.headers["Mcp-Name"]
}

mcp_name_matches if {
	input.body.method == "tools/call"
	is_string(input.headers["Mcp-Name"])
	is_string(input.body.params.name)
	trim_space(input.headers["Mcp-Name"]) == trim_space(input.body.params.name)
}

header_mismatch if {
	not mcp_method_matches
}

header_mismatch if {
	not mcp_name_matches
}

# 2. Runtime Tool-Description SHA-256 Verification (-32021 ToolDescriptionHashMismatch)
tool_hash_valid if {
	input.body.method == "tools/list"
}

tool_hash_valid if {
	input.body.method == "tools/call"
	tool_name := trim_space(input.body.params.name)
	expected := pinned_tool_hashes[tool_name]
	provided := lower(trim_space(input.headers["Mcp-Tool-Hash"]))
	provided == expected
}

tool_hash_valid if {
	input.body.method == "tools/call"
	tool_name := trim_space(input.body.params.name)
	expected := pinned_tool_hashes[tool_name]
	not input.headers["Mcp-Tool-Hash"]
	is_string(input.tool_description)
	computed := crypto.sha256(concat("\n", [tool_name, trim_space(input.tool_description)]))
	computed == expected
}

# 3. Codex-Style Sandbox & Loopback Egress Invariants
sandbox_profile_valid if {
	not input.sandbox
}

sandbox_profile_valid if {
	input.sandbox.git_readonly == true
	input.sandbox.vscode_readonly == true
	input.sandbox.network_egress in {"none", "127.0.0.1"}
}

error_code := -32020 if {
	header_mismatch
} else := -32021 if {
	not tool_hash_valid
}

allow if {
	not header_mismatch
	tool_hash_valid
	sandbox_profile_valid
}
