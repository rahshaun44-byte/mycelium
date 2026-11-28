# Milestone M7: TPM Hardware Attestation & Clean-Room Reproducibility Audit (Priorities 5 & 6)

**System**: QuantumFlex — A Formally Verified Security Decision Engine with Runtime Integrity and Hardware-Anchored Assurance  
**Audit Date**: 2026-11-27  
**Audit Scope**: Independent verification of TPM 2.0 hardware-anchor boundaries (Priority 5) and clean-environment 9-gate reproducibility (Priority 6).

---

## 1. Priority 5: TPM 2.0 / Hardware Attestation Audit

### 1.1 Live Host Hardware Probe (Read-Only)

| Check | Command / Interface | Observed Result |
| :--- | :--- | :--- |
| **TPM Device Nodes** | `ls -la /dev/tpm*` | `/dev/tpm0` (`tss:root`) and `/dev/tpmrm0` (`tss:tss`) present and accessible (`tss` group). |
| **TPM 2.0 Fixed Properties** | `tpm2_getcap properties-fixed` | Family `2.0`, Revision `1.59`, Manufacturer `MSFT` (`0x4D534654`), Vendor `Pluton.TPM.A`. |
| **Live PCR 12 Read** | `TPMCheckpointAnchor(use_virtual=False).read_pcr_value()` | `(True, '0x0000000000000000000000000000000000000000000000000000000000000000')` |
| **Live NVRAM `0x1c00010` Read** | `TPMCheckpointAnchor(use_virtual=False).read_nvram_anchor()` | `(True, '1bd4f4c94b8843d4641b7d147bc7ee5376983d9200aae4cdb5658294adc0402a')` (32-byte anchor present). |
| **Software Simulator** | `which swtpm` | `/usr/bin/swtpm` installed for isolated CI testing. |

### 1.2 Live Hardware vs. Mocked Test Boundaries (Finding M7-5)

To keep assurance claims strictly defensible, the audit records three explicit boundaries:

1. **Unit tests run against `VirtualTPMState` (not live silicon)**:
   - [`tests/test_hardware_anchor.py`](file:///home/quant/mycelium/tests/test_hardware_anchor.py) (`10/10` PASS) exercises `TPMCheckpointAnchor(use_virtual=True)` with `VirtualTPMState` so fault injection (unavailable TPM, interrupted NV write, NVRAM/PCR divergence, unauthorized caller) is deterministic and non-destructive.
   - [`tests/test_qfsv01_hardware_identity.py`](file:///home/quant/mycelium/tests/test_qfsv01_hardware_identity.py) (`5/5` PASS) verifies enrolled P-256 hardware-identity signature validation and nonce replay protection.
2. **Default constructor posture**:
   - `TPMCheckpointAnchor.__init__` in [`sentinel/hardware/tpm_anchor.py`](file:///home/quant/mycelium/sentinel/hardware/tpm_anchor.py) defaults to `use_virtual=True`. Production deployments binding to physical silicon must explicitly instantiate `TPMCheckpointAnchor(use_virtual=False)` and enforce `require_hardware_anchor=True`.
3. **Local TPM Integrity vs. Remote TPM Quote Attestation**:
   - `TPMCheckpointAnchor` performs **local** `tpm2_nvread` / `tpm2_pcrread` / `tpm2_pcrextend` operations against `/dev/tpmrm0` (binding local ledger checkpoints to local hardware state).
   - It does **not** yet generate or verify **remote EK/AK-certified TPM 2.0 Quotes** (`tpm2_quote` verified by a remote verifier against the manufacturer's Endorsement Key certificate chain). Any external description must refer to this layer as **local TPM 2.0 NVRAM/PCR anchoring**, not remote EK/AK quote attestation.

---

## 2. Priority 6: Clean-Room Reproducibility Audit

### 2.1 Finding M7-6 (Portability Fix)

Scanning all post-submission v2 scripts revealed hardcoded `/home/quant/` fallback paths in:
- [`scripts/verify_formal_core_v2.sh`](file:///home/quant/mycelium/scripts/verify_formal_core_v2.sh)
- [`scripts/build_differential_v2.sh`](file:///home/quant/mycelium/scripts/build_differential_v2.sh)
- [`tests/test_m7_abi_and_provenance.py`](file:///home/quant/mycelium/tests/test_m7_abi_and_provenance.py)

All three were updated to resolve via `PATH` first, then `${HOME}/.local/...` (`Path.home()`), eliminating username-specific assumptions. (Pinned October 31 submission files were not touched.)

### 2.2 Clean-Environment Execution Verification

Executed the full 9-gate verification suite under a stripped environment (`env -i`) with no custom shell exports, `PYTHONPATH`, `LD_LIBRARY_PATH`, or pre-activated virtualenv:

```bash
env -i HOME="${HOME}" PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin" ./scripts/verify_all.sh
```

**Result**: Exit code `0` — **All 9/9 gates passed**, and `build_check/libquantumflex_core_v2.so` reproduced bit-identically with SHA-256:

```text
d93ad416c2792a714a1ce0e3e29c776de62dc1637dd631ff3d4652801102f2a7
```

### 2.3 Reference Toolchain Versions

| Component | Version Observed |
| :--- | :--- |
| **OS / Kernel** | `Linux 7.0.0-44-generic x86_64` |
| **C11 Compiler** | `gcc (Ubuntu 15.2.0-16ubuntu1) 15.2.0` |
| **Python** | `Python 3.14.4` (`pytest 9.0.2`, `cryptography` Ed25519) |
| **OPA** | `0.68.0` |
| **F\* / KaRaMeL** | `F* 2026.09.27` / KaRaMeL `9abbb865b10a0cd5c557da81c024c3965cb6ff53` (bundled Z3 via F\*) |

### 2.4 Independent Engineer Clean-Room Checklist

An external engineer reproducing all 9 gates on a fresh Linux x86_64 machine needs:
1. Clone repository at the audited commit and create a Python 3.10+ virtualenv with `pytest` and `cryptography` installed (`.venv/`).
2. Install `gcc`, `opa` (`>= 0.68.0`), and `F* 2026.09.27` + `KaRaMeL` on `PATH` (or `$HOME/.local/bin`).
3. Run:
   ```bash
   env -i HOME="$HOME" PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" ./scripts/verify_all.sh
   ```
4. Confirm all 9 gates exit `0` and `Gate 1` + `Gate 2` confirm zero drift on the October 31 submission baseline.
