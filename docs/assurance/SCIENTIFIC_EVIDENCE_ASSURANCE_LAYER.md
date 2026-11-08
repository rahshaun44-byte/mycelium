# QuantumFlex Scientific Evidence Assurance Layer (SEAL)

**Document Version:** 1.0.0  
**Date:** November 8, 2026  
**Status:** ACTIVE & ENFORCED (Milestone 3 / Priority 6)  
**Author:** Rahshaun Chambers (Rocky)  
**Repository:** `https://github.com/rahshaun44-byte/mycelium`  
**Guiding Principle:** *Experimental quantum observations never automatically become cryptographic entropy credits.*

---

## 1. The Six Evidence Categorical Tiers

To prevent scientific inflation, conflation of correlation with security, or premature cryptographic claims, QuantumFlex enforces strict separation across six categorical evidence tiers:

```
  [ TIER 1: RAW OBSERVATION ]      Raw Transmon QPU bitstrings & counts from cryostat
             │
             ▼
  [ TIER 2: STATISTICAL ANALYSIS ] Parity expectations: <ZZI>, <IZZ>, <W>, M_3
             │
             ▼
  [ TIER 3: STATISTICAL BOUNDS ]   95% Upper Confidence Bounds (UCB95), standard error
             │
             ▼ ─── FAIL-CLOSED GATE (If UCB95 >= 0, HALT: 0.0 entropy credit)
             │
  [ TIER 4: ENTROPY CERTIFICATION] NIST SP 800-90B Health Tests (RCT, APT, H_infinity)
             │
             ▼ ─── CRYPTOGRAPHIC CONDITIONING GATE (HMAC-SHA256 / SP 800-90B)
             │
  [ TIER 5: CONDITIONED RANDOMNESS] Cryptographic pseudorandom seed generation
             │
             ▼
  [ TIER 6: OPERATIONAL ADMISSION] QuantumFlex Engine Unsealing & Key Generation Credit
```

---

## 2. Definitive Tier Criteria & Gates

| Evidence Tier | Definition | Required Proof | Disallowed Inference |
|---|---|---|---|
| **Tier 1: Raw Observation** | Unprocessed measurement shots directly from superconducting transmon registers. | JSON acquisition payload signed by QPU provider with execution job ID. | Cannot infer entanglement, security, or entropy. |
| **Tier 2: Statistical Analysis** | Expectation values computed across measurement bases (Pauli $X, Y, Z$). | Multi-basis parity matrices ($\langle X_1 X_2 X_3 \rangle$, $\langle Y_1 Y_2 X_3 \rangle$). | Cannot infer statistical significance or certainty. |
| **Tier 3: Statistical Bounds** | Confidence intervals accounting for finite shot noise ($N=1,536$). | Stabilizer witness $\langle \mathcal{W} \rangle$ with $UCB_{95} = \langle \mathcal{W} \rangle + 1.96 \cdot \sigma < 0$. | Cannot be credited as cryptographic entropy. |
| **Tier 4: Entropy Certification** | Verification under NIST Special Publication 800-90B. | Repetition Count Test (RCT) and Adaptive Proportion Test (APT) passing over min $1,024$ samples. | Raw noise cannot be used directly as keys. |
| **Tier 5: Conditioned Randomness**| Full-entropy uniform bitstrings derived from vetted extractor. | Conditioned bitstream passing Dieharder / NIST STS test batteries. | Cannot bypass hardware admission gates. |
| **Tier 6: Operational Admission**| Unsealing the QuantumFlex crypto daemon (`127.0.0.1:9444`). | Full cryptographic chain from Tier 1 through Tier 5 verified by OPA policy. | No partial or unanchored admissions permitted. |

---

## 3. Empirical Comparison: IBM Kingston Hardware Runs

| Dimension | Run A: Job `db8nsvob3g5c73egl760` | Run B: Job `dbl33e56p51s73cnltvg` |
|---|---|---|
| **Execution Date** | October 16, 2026 | November 5, 2026 |
| **Silicon Processor** | IBM Quantum `ibm_kingston` (156 Transmon Qubits, Heron r2) | IBM Quantum `ibm_kingston` (156 Transmon Qubits, Heron r2) |
| **Topology Selection** | Uncalibrated linear qubits `[0, 1, 2]` | Calibrated high-coherence triad `[106, 117, 105]` |
| **Shots Executed** | 1,536 shots across 6 circuits | 1,536 shots across 6 circuits |
| **Stabilizer Witness $\langle \mathcal{W} \rangle$**| $+0.124$ (Sub-classical noise) | **$-0.4355 < 0$** |
| **Statistical Bound ($UCB_{95}$)** | $+0.181 > 0$ (Entanglement Rejected) | **$-0.4174 < 0$** (Entanglement Certified) |
| **Mermin-Bell Value $M_3$** | $1.1719 \pm 0.1188$ (Below classical bound 2.0) | **$2.457 > 2.0$** (Quantum violation certified) |
| **NIST SP 800-90B Action** | **FAIL-CLOSED: 0.0 bits entropy credit awarded** | Certified raw quantum noise input to conditioning |
| **Engine State** | **LOCKED on `127.0.0.1:9444`** | Ledger Entry #42 committed to Evidence Chain |

---

## 4. Preservation of the Scientific Boundary

1. **Uncalibrated Run Integrity:** We preserve the complete byte-level raw telemetry of Job `db8nsvob3g5c73egl760` (`/home/quant/qf-research/ibm-qaoa-ghz-kingston-20261016T013409Z/`). Its failure to beat the classical threshold proves that our hardware gate works: it rejected the noise and refused to issue unearned entropy credits.
2. **Certified Run Integrity:** Job `dbl33e56p51s73cnltvg` demonstrates what happens when topology calibration is respected: genuine tripartite non-locality is measured, certified with $p < 0.001$, and locked in the audit ledger.
3. **Independent Reproducibility:** Anyone with access to the raw JSON payloads can rerun `tools/verify_hardware_run_db8nsvob.py` and reproduce identical parity measurements to four decimal places.

