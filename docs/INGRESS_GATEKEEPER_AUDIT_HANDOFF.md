# Ingress Gatekeeper Audit Handoff (verified 2026-11-24, qfx-yoga)

## Architecture Overview

- **Ingress:** every service binds `127.0.0.1`. `tailscale serve` (tailnet only, no Funnel) forwards :8000, :8080, :9000, :9001 and :443→:9001. The ACL admits only `tag:mobile`.
- **Policy:** OPA 0.68.0 runs on the host as the user unit `opa-immune` on `127.0.0.1:8181`. It is **not** containerized.
- **Containers:** the only container is rootless Podman `amara-matrix` (Postgres, netavark, `127.0.0.1:5432`).
- **Gatekeeper:**
  - Policy: package `quantumflex.telemetry.gatekeeper`, defined in `sentinel/policies/gatekeeper_attestation.rego`.
  - Defaults: `allow := false`, `route_to_ghost := false`, and `route_to_ghost if not allow`.
  - Dispatcher: `quantumflex-telemetry/src/dispatch/ghost_dispatcher.rs`. It rejects `allow && route_to_ghost` and `!allow && !route_to_ghost`.
  - Ghost sink: `127.0.0.1:19443`.
- **Deployment status:** the dispatcher and the Ghost sink are not deployed, and `golden_manifest` and `active_epoch_nonces` are empty, so live evaluation always routes to Ghost.

## Verification Sequence

1. **Rootless Podman networking:** `podman info --format '{{.Host.Security.Rootless}} {{.Host.NetworkBackend}}'` → `true netavark`. `podman ps` shows only `127.0.0.1:5432`. Then run `ss -ltnp`: no service listens on `0.0.0.0`.
2. **Policy unit tests:** `opa test sentinel/policies/gatekeeper_attestation.rego sentinel/policies/gatekeeper_attestation_test.rego` → `PASS: 12/12`.
3. **Live OPA Rego evaluation:** POST `{"input":{}}` to `localhost:8181/v1/data/quantumflex/telemetry/gatekeeper` → `allow=false`, `route_to_ghost=true`.
4. **Fail-closed on malformed input:** send a body that isn't JSON → HTTP 400. Send wrong types (`"pcr_matches":"yes"`) → `allow=false`.
5. **Dispatcher invariants:** run `cargo test --offline --test ghost_dispatch_tests` in `quantumflex-telemetry/` → 5/5 (overlap rejected, allow never posts, anomaly routed, retry, malformed manifest absorbed).

## Edge-Case Hard Stops

- **Malformed input (fixed 2026-11-24):** `ghost_node_manifest` is now always defined when `allow` is false. Missing or mistyped fields become `<missing>` or `<invalid:TYPE>`, and `structural_anomaly.reason` is `malformed_input`, with the list of problems. Tests: 12/12 Rego, and the Rust test `test_malformed_input_manifest_reaches_ghost_sink`.
- **`allow` can never succeed** until `golden_manifest` and `active_epoch_nonces` are loaded into OPA.
- **Nothing inspects packets.** Inputs are JSON telemetry, and the network gate is the Tailscale ACL.
- **Threat flags change at runtime** through `PUT /v1/data/threat_flags`, so check the live value, not the file.
- **No Ghost sink is running.** `gatekeeper-daemon` has been disabled since 2026-10-20.
