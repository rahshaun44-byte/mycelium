package quantumflex.admission

import rego.v1

default allow := false

valid_roles := {
    "stream_worker",
    "mobile_hud",
    "sovereign_host",
}

is_revoked(node_id) if {
    data.quantumflex.admission.revoked_nodes[node_id].revoked == true
}

allow if {
    valid_roles[input.role]
    not is_revoked(input.node_id)
}

