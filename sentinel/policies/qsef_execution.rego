package quantumflex.qsef

import rego.v1

default allow := false

forbidden_db_tools := {
	"execute_sql",
	"apply_migration_direct",
	"supabase_mcp_write",
	"grok_bot_db_mutate",
	"raw_postgres_ddl",
	"raw_postgres_dml",
}

protected_prefixes := [
	".git",
	".env",
	".continue",
	".bashrc",
	"mcp_layer/security",
	"mcp_layer/circuit_breaker.py",
]

observer_tools := {
	"read_workspace_file",
	"search_workspace",
	"inspect_project_status",
	"inspect_git_status",
	"system_status",
	"ask_athena",
	"query",
	"scientific_inquiry",
	"synthesize_hypothesis",
	"explore_research_frontiers",
	"dashboard_snapshot",
	"api_node_status",
	"tailnet_mesh_status",
	"service_status",
	"circuit_breaker_status",
}

developer_tools := observer_tools | {
	"create_workspace_file",
	"apply_workspace_patch",
	"run_project_tests",
	"run_isolated_tests",
	"evaluate_quality_gate",
	"create_isolated_worktree",
	"remove_isolated_worktree",
	"delete_workspace_file",
	"commit_isolated_worktree",
}

is_protected_resource(res) if {
	some prefix in protected_prefixes
	clean := trim_left(res, "/")
	clean == prefix
}

is_protected_resource(res) if {
	some prefix in protected_prefixes
	clean := trim_left(res, "/")
	startswith(clean, concat("", [prefix, "/"]))
}

zone_allows_tool("OBSERVER", tool) if {
	tool in observer_tools
}

zone_allows_tool("DEVELOPER", tool) if {
	tool in developer_tools
}

zone_allows_tool("ADMINISTRATOR", _)

resource_allowed(_, _, null)

resource_allowed(_, _, "")

resource_allowed(_, _, res) if {
	is_string(res)
	res != ""
	not is_protected_resource(res)
}

resource_allowed("ADMINISTRATOR", tool, res) if {
	is_string(res)
	is_protected_resource(res)
	tool in {"read_workspace_file", "search_workspace"}
}

resolved_target := input.target_resource if {
	is_string(input.target_resource)
	input.target_resource != ""
} else := input.arguments.path if {
	is_string(input.arguments.path)
} else := ""

allow if {
	is_string(input.agent_id)
	trim_space(input.agent_id) != ""
	not input.tool_name in forbidden_db_tools
	zone_allows_tool(input.zone, input.tool_name)
	resource_allowed(input.zone, input.tool_name, resolved_target)
}
