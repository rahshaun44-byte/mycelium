# QF-PROV-01: Independent Quantum Measurement Provenance (PROPOSAL)

| Field | Value |
|---|---|
| Status | **PROPOSED. Offline work only.** Live retrieval is **DEFERRED**: the operator declined to use their own IBM credentials (2026-11-19). No contract change, no IBM API calls, no QPU spend. |
| Date | 2026-11-19 |
| Branch context | `settler-hardening-01` at `e608afb` (on-chain recompute from counts, strict mode) |
| Related | `docs/QF_PROD_RESEAL_02_PROPOSAL.md`; PR #1 |

## Property to establish
> A settlement must not be approved merely because an attester supplies mathematically valid measurements.
> There must also be independently verifiable evidence that those measurements came from the claimed IBM Quantum job.

## What `e608afb` already guarantees and what it doesn't

| Layer | Status at `e608afb` |
|---|---|
| Integrity: SHA-256 binds payload ↔ signed settlement | **Enforced on-chain** |
| Mathematical correctness: F / UCB recomputed from the five circuits' counts | **Enforced on-chain** (`computeGhzMetrics`, exact match with signed values) |
| Authenticity: the counts are what IBM returned for the job ID | **Not established.** `raw_acquisition.json` is an operator-saved file, and fabricated counts are undetectable on-chain. |

## Truth Log Gate

**Why:** the remaining gap in the central claim is authenticity. A dishonest operator controlling the attester key can submit fabricated counts that pass every on-chain check.

**What (this milestone):** design, then implement, a path where someone other than the operator obtains the job's results from IBM and attests to them, and the contract requires that attestation in addition to the existing one.

**Variables:** findings so far, labelled by evidence level.

| # | Question | Finding | Evidence |
|---|---|---|---|
| V1 | What does a completed job expose? | `RuntimeJobV2` offers `job_id`, `backend`, `creation_date`, `status`, `inputs` (submitted PUBs/circuits), `result()` (counts), `metrics()`, `usage()`, `properties()` (backend calibration), `instance` (IBM Cloud CRN), `private`, `session_id`, `tags`, `logs`. | **VERIFIED, offline** introspection of `qiskit-ibm-runtime` 0.50.0 installed on qfx-yoga |
| V2 | Can results be fetched by job ID? | `QiskitRuntimeService.job(job_id)` retrieves a job, but only through an authenticated service with access to the job's IBM Cloud **instance**. A third party needs read access to that instance. | **VERIFIED live 2026-11-19:** a Reader + Viewer Service ID retrieved `dblq0mhkbkrc73co7dqg` (`docs/evidence/qf_prov_01/`) |
| V3 | Does IBM sign results (Option C)? | No signing, attestation or provenance mechanism exists anywhere in the installed SDK (the only "signature" matches are gate instruction signatures). | **VERIFIED for the SDK.** The raw REST API returning something the SDK drops: UNKNOWN, but unlikely |
| V4 | Can the circuits be tied to the claim? | Our raw records already store per-circuit `logical_circuit_sha256`, `isa_circuit_sha256` and `physical_layout`. `job.inputs` should let a verifier recompute these and confirm the job ran the claimed GHZ circuits. | **VERIFIED live:** `job.inputs` returned the circuits; all 5 ISA SHA-256 values recomputed from them **match** the record |
| V4a | Is the committed acquisition script the one behind the records? | `tools/run_qaoa_and_ghz_kingston.py` (tracked in git) rebuilds all five GHZ circuits whose `sha256(qasm3.dumps(...))` **match** the recorded `logical_circuit_sha256` for `dblq0mhkbkrc73co7dqg` and `dbl33e56p51s73cnltvg`. The `db8nsvob3g5c73egl760` record predates circuit hashing, so it cannot be checked this way. This ties the records to code in git, **not** to what IBM executed. | **VERIFIED offline**, `tests/test_qf_prov_circuit_identity.py` |
| V5 | What are retention and private jobs? | `private` jobs may not keep retrievable inputs/results, and the retention period is not known. | Partly VERIFIED: a 15-day-old non-private job's inputs and results were retrievable. The retention limit and private-job behaviour are still UNKNOWN |
| V6 | Is the canonical encoding reproducible? | The canonical payload `abi.encode(jobId, rawSha, GhzCounts)` is deterministic **given** the counts, and the counts map from `result()` by bitstring. Whether two retrievals return identical counts: UNKNOWN until tested. | **VERIFIED:** live digest `989e851f…` == offline digest from the saved file. Two *independent* retrievals: not yet |

## Design options

| Option | Architecture | What it proves | Residual trust |
|---|---|---|---|
| **A** | One independent verifier (not the operator) holds read-only instance access, fetches `job(job_id)` over TLS, checks circuits (V4) and backend, builds the canonical payload, and signs `(jobId, backend, payloadHash, rawSha?)` | IBM's API, as observed by an independent party, returned these counts for this job | Verifier honesty; IBM's API; TLS |
| **B** | Like A, but k-of-n independent verifiers must sign the same payload hash | The same, with no single-verifier trust | Collusion of k verifiers; IBM; TLS |
| **C** | IBM-signed execution receipt | Provider-signed origin | **Not available** in the SDK (V3) |
| **D** | The existing attester fetches and signs | Process hygiene only | **No independence.** It is the operator itself. |
| **E** (research) | zkTLS / TLSNotary-style proof that the HTTPS response came from IBM's API, verified off-chain or on-chain | The response was served by IBM's TLS endpoint, **without trusting any verifier** | IBM; protocol and implementation maturity; cost |

**Recommendation:** **B** (start with a 1-of-1 "A" deployment and grow to k-of-n), with **E** tracked as research. C is ruled out for now by V3.

## Proposed verification chain
```
IBM Quantum job (job_id, backend)
   │  independent verifier(s): read-only instance access, TLS
   ▼
job.inputs  ──► recompute logical/ISA circuit SHA-256 ─► must match the claimed GHZ circuits
job.result() ─► per-circuit counts ─► canonical payload abi.encode(jobId, rawSha, GhzCounts)
   │
   ▼  each verifier signs ProvenanceAttestation{jobId, backendHash, payloadHash, circuitSetHash, retrievedAt}
QuantumFlexUSDCSettler (recompute path)
   ├─ sha256(payload) == blockHash                          (existing)
   ├─ computeGhzMetrics(counts) == signed metrics            (existing, e608afb)
   ├─ k-of-n PROVENANCE verifier signatures over payloadHash (NEW, separate key registry)
   ├─ attester M-of-N signatures                             (existing)
   └─ replay guard, payout cap, strict mode                  (existing, unchanged)
   ▼
fail-closed settlement
```

## Contract requirements (future implementation)
- A **separate provenance-verifier key registry** and threshold, independent of the attester registry. No key may be in both, so the operator cannot sign both roles.
- Provenance signatures over a typed EIP-712 `ProvenanceAttestation` bound to `jobId`, a backend identifier, `payloadHash` and a circuit-set hash.
- **Fail closed:** missing or insufficient provenance signatures revert. Strict mode stays; the legacy path stays disabled by default.
- Gas: measure the k extra P-256 verifications (OpenZeppelin `P256`, or RIP-7212 where available) before fixing k.

## Open questions
1. Can a non-operator principal get **read-only** access to the instance's jobs (IBM Cloud IAM roles)? Without it, A and B reduce to D.
2. Do two independent retrievals return byte-identical counts? (V6)
3. Retention, private jobs and API version drift (V5): how long is a job's result retrievable, and what happens after?
4. How is a verifier stopped from signing fabricated metadata? (Answer: the payload hash is recomputed by each verifier from IBM's response, and k-of-n limits single-verifier lies. A verifier colluding with the operator is the residual risk.)
5. Gas budget for k extra signatures plus the existing path.
6. Verifier key custody: is hardware-backed (StrongBox / TPM) required?

## Acceptance criteria
| Requirement | Expected |
|---|---|
| Independent IBM retrieval by a non-operator principal | Demonstrated |
| Job identity, backend and circuit hashes | Verified against the raw record |
| Measurement digest | Independently reproduced by ≥2 retrievals |
| Provenance signature(s) | Verified on-chain, separate registry |
| Fabricated or altered measurements | Rejected |
| Missing provenance | Rejected (fail closed) |
| Existing positive control (`dblq0mhkbkrc73co7dqg`) | Still settles |
| Existing negative control (`db8nsvob3g5c73egl760`) | Still reverts |
| QF-VER-01, QF-SAN-01, sealed manifest | Unchanged |

## Boundary that must stay explicit
An independently retrieved IBM result proves **consistency with IBM's API record as seen by independent parties.** Without an IBM-signed receipt (unavailable, V3) or a zkTLS proof (Option E), it is **not** cryptographic proof of hardware origin, and IBM itself remains trusted.

## Scope restrictions
No change to QF-VER-01, QF-SAN-01, frozen Sentinel components or the sealed production manifest. No settlement-contract change during design. No new QPU spend (retrieving existing jobs costs no QPU time). No mainnet deployment. The NLnet grant track stays separate. **The first live step (one read-only retrieval of an existing job) needs explicit operator approval and credentials.**

## Status and next steps
- **Done (offline):** `tools/qf_prov_retrieve.py`, a read-only retrieval and measurement-digest tool with 11 offline tests (ABI encoding byte-identical to `cast`). Also the circuit-identity regression in V4a. Offline digests: `dblq0mhkbkrc73co7dqg` = `989e851f507b95d9…`, `db8nsvob3g5c73egl760` = `cc0982e274c80a7a…`.
- **Done (live, 2026-11-19):** first read-only retrieval of `dblq0mhkbkrc73co7dqg` via a dedicated **Reader-only Service ID** (not the operator's personal credentials). **All checks match:** job, backend, counts, ISA circuit hashes, digest `989e851f507b95d9…`. Evidence: `docs/evidence/qf_prov_01/`. **Caveat:** that Service ID is in the operator's own account, so this is not yet an *independent* verifier.
- **Done (live):** negative control `db8nsvob3g5c73egl760` retrieved: counts and digest `cc0982e2…` match the saved record. Its ISA circuits are **identical** to the positive control's (same compiled experiment, same qubits).
- **Done (live):** `dbl33e56p51s73cnltvg` (Nov 3) retrieved: matches both saved copies, digest `e11c0805…`, same ISA circuits. All three Kingston jobs are one compiled experiment on qubits [0,1,2]. The Oct 16 failure is attributable to device conditions, not circuit or shot count.
- **Done (live):** Marrakesh `db97j9s24mrc7383jm50` (single Z-basis GHZ circuit) retrieved with `--layout raw`: counts match ledger entry #38. Its ISA circuit equals the Kingston ZZZ circuit. **Correction:** its "93.07% fidelity" is a GHZ *population*, not a fidelity.
- **Done (live):** both Fez Bell jobs: `db8r00tckpjs73b1i2b0` (Solidity `fezPayload`) and `dbfaqmvpc3tc739n3ccg` (ledger #41). Earlier briefings merged them into one. Counts match, and both used the same Bell ISA circuit. **All six QPU jobs referenced by the tests and ledger fixture now match IBM's record.**
- **Verifier kit for the independent run:** `qf-prov-01-verifier-kit-d8408df.tar.gz`, built by `git archive` from commit `d8408df` (plus README and pinned requirements), tarball SHA-256 `69f59e2ec7a04d63d80430b717cf37b0567fa6742417914899e1899b5faa20f5`. The kit integrity check, the offline self-test and the provenance tests pass on Python **3.12.15**, **3.13.16** and **3.14**, each in a clean environment with only the kit's pinned requirements (3.12 and 3.13 via uv-managed interpreters). An independent verifier's report is compared against `OPERATOR_BASELINE_VERIFICATION.json` **for this exact kit**. Receipts written after `d8408df` record file names instead of absolute local paths. Existing evidence is unchanged.
- **Still open:** a second, **independent** principal (another person with Reader, own account) reproducing the retrieved digests; the contract integration.
- **Credentials:** the operator's personal credentials are not used. Live retrieval resumes only with a separate principal: preferably a second person invited to the instance with `Reader`, using **their own** account (which is also the genuinely independent option), or, only if the operator opts in, a dedicated `Reader`-only Service ID.
- Until then, **provenance is unproven**, and the boundary statement in PR #1 stands unchanged.

When a separate principal exists (each step needs approval):
1. That principal runs `qf_prov_retrieve.py --live --job-id dblq0mhkbkrc73co7dqg --compare-record …`. This answers V2, V4, V5 and V6.
2. A second independent principal repeats step 1, and the two digests are compared.
3. Contract: provenance registry and recompute-path requirement, tests first.
