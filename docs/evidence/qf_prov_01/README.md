# QF-PROV-01: first live read-only retrieval (evidence)

| Field | Value |
|---|---|
| Date | 2026-11-19 |
| Job | `dblq0mhkbkrc73co7dqg` (ibm_kingston, Nov 4 2026, positive control) |
| Tool | `tools/qf_prov_retrieve.py` at `274e62c` (`qf-prov-01` branch), `--live --channel ibm_cloud` (default) |
| Principal | Dedicated IBM Cloud **Service ID** with **service role `Reader` + platform role `Viewer`** on the operator's instance only (cannot create, cancel or delete jobs, or spend QPU time). The operator's personal credentials were **not** used. |
| IBM calls made | `service.job(id)` → `status()`, `backend()`, `result()`, `inputs` (read only). No QPU time. |
| Run host | qfx-yoga |

## Result (VERIFIED): all checks match
| Check | Live (IBM API) vs saved `raw_acquisition.json` |
|---|---|
| Job ID / status | `dblq0mhkbkrc73co7dqg`, `DONE` |
| Backend | `ibm_kingston`, **match** |
| Counts, all five GHZ circuits (ZZZ, XXX, XYY, YXY, YYX) | **match** |
| ISA circuit SHA-256 (`sha256(qasm3.dumps(circuit))` recomputed from `job.inputs`) | **match** (all 5) |
| Measurement digest `sha256(abi.encode(jobId, backend, uint32[8][5] counts))` | **`989e851f507b95d9036b0065d187187b9ada02d84b4e569a47241fe5b7867955`**, identical to the offline digest from the saved file |
| GHZ metrics from IBM's counts (contract integer formula) | 9438 bps / −4357 bps |

Files: `LIVE_RECEIPT_dblq0mhkbkrc73co7dqg.json` (from IBM, includes the comparison) and `OFFLINE_RECEIPT_dblq0mhkbkrc73co7dqg.json` (from the saved file). Both are verified by `SHA256SUMS`.

### Repeat with a replacement key (2026-11-19)
After the exposed key was retired, a **new key on the same Reader Service ID** (`qf-prov-verifier-1-key`, downloaded rather than pasted) repeated the identical read-only retrieval: `all_match: true`, digest **`989e851f507b95d9…`**, equal to both the offline receipt and the first live receipt, with the same counts and ISA circuit hashes. This shows the result is stable across keys. It adds **no independence**: it is the same principal in the operator's account. The receipt was not stored separately.

## Negative control: `db8nsvob3g5c73egl760` (2026-11-19, same Reader Service ID)
| Check | Live (IBM API) vs saved `raw_acquisition.json` (Oct 16) |
|---|---|
| Job ID / status / backend | `db8nsvob3g5c73egl760`, `DONE`, `ibm_kingston`, **match** |
| Counts, all five GHZ circuits (256 shots each) | **match** |
| Measurement digest | **`cc0982e274c80a7ae906e669b5dde6e6f0713005ac4b8f63b31cf5ce88a8b539`**, identical to the offline digest |
| GHZ metrics from IBM's counts | 5078 bps / +322 bps (fails the contract policy, as recorded) |
| ISA circuit SHA-256 | The record **predates circuit hashing**, so the live hashes are reported but **not compared** (tool note; fixed in `3b11260` so that absence is not miscounted as a mismatch) |

**Cross-job finding (VERIFIED from IBM's `job.inputs`):** all five ISA circuit hashes IBM returned for the Oct 16 negative control are **identical** to those of the Nov 4 positive control (`dblq0mhkbkrc73co7dqg`), on the same physical qubits `[0, 1, 2]`. The negative control is the **same compiled experiment**, not a different or weaker circuit. The outcome difference reflects device and run conditions on each date, not a change of circuit (see the cross-job finding below: the Nov 3 run at the same 256 shots certified).

Files: `LIVE_RECEIPT_db8nsvob3g5c73egl760.json`, `OFFLINE_RECEIPT_db8nsvob3g5c73egl760.json`.

## Certified run: `dbl33e56p51s73cnltvg` (Nov 3, 2026; same Reader Service ID)
Two saved copies of this job exist (`…20261103T192237Z` and `…20261103T214608Z`, retrieved 19:22 and 21:46 UTC). The files differ only in retrieval metadata, and both pass their checksums. The live receipt was compared against **both**.

| Check | Result vs both saved copies |
|---|---|
| Job / status / backend | `dbl33e56p51s73cnltvg`, `DONE`, `ibm_kingston`, **match** |
| Counts, all five GHZ circuits (256 shots each) | **match** |
| ISA circuit SHA-256 (from `job.inputs`) | **match** (all 5) |
| Measurement digest | **`e11c0805011cee51b7057c5a5fa78851653dde6553cc494678cb92bc99a79c0b`** (offline == live) |
| GHZ metrics | 9355 bps / −4174 bps (the values used by `test_KingstonHeronR2_GHZAndQAOASettles`) |

Files: `LIVE_RECEIPT_dbl33e56p51s73cnltvg.json`, `OFFLINE_RECEIPT_dbl33e56p51s73cnltvg.json` (from the 214608Z copy).

## Cross-job finding: one experiment, three outcomes (VERIFIED from IBM `job.inputs`)
All three retrieved ibm_kingston jobs ran **byte-identical ISA circuits** on physical qubits `[0, 1, 2]`:

| Job | Date | Shots/circuit | F (GHZ) | UCB bps | Contract policy |
|---|---|---|---|---|---|
| `db8nsvob3g5c73egl760` | Oct 16 | 256 | 0.508 | +322 | **rejects** |
| `dbl33e56p51s73cnltvg` | Nov 3 | 256 | 0.9355 | −4174 | settles |
| `dblq0mhkbkrc73co7dqg` | Nov 4 | 1,024 | 0.9438 | −4357 | settles |

Because the Nov 3 run used the **same 256 shots** as the Oct 16 run and still certified, the Oct 16 failure is attributable to **device and run conditions on that date**, not to the circuit or the shot count. This corrects an earlier note in this README, which also cited shot count. The positive/negative contrast is therefore a like-for-like control: identical compiled experiment, different hardware outcome.

## Marrakesh run: `db97j9s24mrc7383jm50` (Oct 16, 2026; same Reader Service ID; `--layout raw`)
No raw acquisition file exists for this job. Its counts are recorded only in the evidence ledger (`tests/fixtures/evidence_ledger.jsonl`, entry #38) and in `marrakeshPayload` in `test/solidity/QuantumFlexUSDCSettler.t.sol`, and those two agree. The reference for comparison is `REFERENCE_COUNTS_db97j9s24mrc7383jm50_ledger38.json`, extracted from entry #38.

| Check | Live (IBM API) vs ledger entry #38 |
|---|---|
| Job / status / backend | `db97j9s24mrc7383jm50`, `DONE`, `ibm_marrakesh`, **match** |
| Circuits | **1** (single GHZ circuit, Z basis), 1,024 shots |
| Counts | **match**: `000`=486, `111`=467, others 71 |
| Digest (`--layout raw`: sha256 of canonical JSON {job_id, backend, pubs}) | `1d23759b0de2986fa823200c5fc657b622c3fc1694dcee07b058694211b8595b` |
| ISA circuit SHA-256 | `aec1b60c5812…`: **identical** (all 64 hex) to the Kingston ZZZ circuit of `dblq0mhkbkrc73co7dqg`. The same compiled GHZ circuit ran on a different processor. |

**Correction for all documents that cite "93.07% GHZ fidelity" for this run:** 0.9307 is the **GHZ population** (000 + 111) / 1024. A single Z-basis circuit cannot measure GHZ fidelity, which needs the X/Y parity circuits as in the Kingston witness. This run is therefore **not** compatible with the on-chain recompute path (which needs all five circuits), and its legacy-path settlement uses an attester-supplied 9307 bps. The ledger's own `circuit_sha256` (`6e4968f9…`) uses a different hashing method from the tool's `qasm3` hash and was not compared.

Files: `LIVE_RECEIPT_db97j9s24mrc7383jm50.json`, `REFERENCE_COUNTS_db97j9s24mrc7383jm50_ledger38.json`.

## Fez runs: two distinct Bell-state jobs (same Reader Service ID; `--layout raw`)
Earlier briefings merged these into one "Entry #41, 92.58% (92.19% in fixture)". They are **two different jobs**, and both were retrieved:

| Job | Recorded in | Counts (00/01/10/11) | (00+11)/256 | Live vs record | Digest |
|---|---|---|---|---|---|
| `db8r00tckpjs73b1i2b0` | `fezPayload` in `test/solidity/QuantumFlexUSDCSettler.t.sol` | 104 / 10 / 9 / 133 | 0.9258 | **match** (job, backend, 1 circuit, counts) | `4f5a08825d9c82fc47001eda9798f9f0fbbc819d8f32f1ca4c5d831993021527` |
| `dbfaqmvpc3tc739n3ccg` | evidence ledger entry #41 (used by `tests/test_circle_usdc_settlement.py`) | 130 / 13 / 7 / 106 | 0.9219 | **match** | `0dab6dcef18f72bc10b8dd3301b732ac075c324a0e7985750514c1f350f3c6c6` |

Both are single **2-qubit Bell** circuits (256 shots, `DONE`, `ibm_fez`), and both ran the **identical ISA circuit** (`80664a4c0230…`). As with Marrakesh, the "correlation" is a Bell-state **population** ((00 + 11) / shots), not a fidelity or a CHSH-type correlation.

Files: `LIVE_RECEIPT_db8r00tckpjs73b1i2b0.json`, `LIVE_RECEIPT_dbfaqmvpc3tc739n3ccg.json`, `REFERENCE_COUNTS_db8r00tckpjs73b1i2b0_soliditytest.json`, `REFERENCE_COUNTS_dbfaqmvpc3tc739n3ccg_ledger41.json`.

## Summary: every QPU job referenced in the settlement tests and ledger fixture
| Job | Backend | Circuit set | Live vs saved | Digest (prefix) |
|---|---|---|---|---|
| `dblq0mhkbkrc73co7dqg` | ibm_kingston | 5-circuit GHZ witness | match (+ ISA) | `989e851f…` |
| `dbl33e56p51s73cnltvg` | ibm_kingston | 5-circuit GHZ witness | match (+ ISA), both copies | `e11c0805…` |
| `db8nsvob3g5c73egl760` | ibm_kingston | 5-circuit GHZ witness | match (ISA not in record) | `cc0982e2…` |
| `db97j9s24mrc7383jm50` | ibm_marrakesh | 1 GHZ circuit (Z basis) | match | `1d23759b…` |
| `db8r00tckpjs73b1i2b0` | ibm_fez | 1 Bell circuit | match | `4f5a0882…` |
| `dbfaqmvpc3tc739n3ccg` | ibm_fez | 1 Bell circuit | match | `0dab6dce…` |

All six saved records agree with IBM's API record. The three Kingston jobs and the Marrakesh job share the same compiled GHZ ZZZ circuit, and the two Fez jobs share one Bell circuit. **All retrievals used the operator's own Reader Service ID, so none is yet independent.**

## Operator baseline: verifier-kit run (2026-11-19)
`OPERATOR_BASELINE_VERIFICATION.json` is the report from `tools/qf_prov_verify_all.py` (commit `2c05ae5`), run
once with the operator's Reader Service ID: **OVERALL PASS**, all six jobs, every ISA circuit hash checked,
and the negative control reproduced as **rejects**. The IBM SDK logged that the saved personal account was
not used. **This is the baseline an independent verifier's `my_verification.json` is compared against**: the
per-job `measurement_digest_sha256`, `isa_circuit_sha256`, metrics/population and decision must all be
equal. It is not itself independent.

## What this establishes
- IBM's API record of this job, read through a separate Reader-only credential, returns **the same counts and the same executed circuits** as the operator's saved evidence file. The saved file was not edited or fabricated after retrieval.
- IBM recorded executing exactly the GHZ circuits that the committed `tools/run_qaoa_and_ghz_kingston.py` builds (see V4a in `docs/QF_PROV_01_PROPOSAL.md`).

## What this does NOT establish
- **Independence:** the Service ID belongs to the operator's own account, so this is a check by the operator. QF-PROV-01's success criterion requires a **second, independent** principal (a different person with Reader, using their own account) to obtain the same digest.
- **Hardware origin:** IBM signs nothing (V3). This is agreement with IBM's API record, not cryptographic proof that a QPU produced the counts. IBM remains trusted.
- Only jobs referenced by the settlement tests and ledger fixture were retrieved; other qf-research pilot jobs were not.

## Credential handling
The key was loaded from a `600`-permission env file outside the repo into a single subshell. It never appeared in tool output (checked programmatically) or in these files. A first attempt failed at IAM sign-in (`Provided API key could not be found`) with a 43-character key, which was probably truncated in copying. The second, 44-character key succeeded. **That key was pasted into a chat session and must be treated as exposed: delete it in IBM Cloud.**

## Reproduce (any Reader principal)
```
export QF_PROV_IBM_API_KEY=<reader key>  QF_PROV_IBM_INSTANCE=<instance CRN>
venv/bin/python3 tools/qf_prov_retrieve.py --live --job-id dblq0mhkbkrc73co7dqg \
  --compare-record <path>/ibm-qaoa-ghz-kingston-20261104T211541Z/raw_acquisition.json
# expect "all_match": true and measurement_digest_sha256 = 989e851f507b95d9…
```
