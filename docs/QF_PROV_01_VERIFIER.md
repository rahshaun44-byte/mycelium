# QF-PROV-01: Independent Verifier Guide

**Goal:** someone other than the operator, using **their own IBM account**, re-retrieves six IBM Quantum
jobs and confirms that the counts, executed circuits and settle/reject decisions match what QuantumFlex
recorded. Your run is the *independent* half of QF-PROV-01. The operator's own run already matched.

## What you need
1. **Your own IBM Cloud account**, invited by the operator to the IBM Quantum instance that ran the jobs,
   with service role **`Reader`** and platform role **`Viewer`** on that instance only. Don't use an API
   key the operator gives you; that would not be independent. `Reader` cannot create, cancel or delete
   jobs, and costs no QPU time.
2. An API key **you** create under your own account, plus the instance **CRN**. Copy the CRN from your IBM
   Cloud console (Resource list → Quantum → the instance).
3. This repository at branch `qf-prov-01`, with Python 3.12+ and `qiskit==2.5.2`, `qiskit-ibm-runtime==0.50.0`.

## Run it (one command, read-only)
```bash
read -rsp "Your Reader API key: " QF_PROV_IBM_API_KEY; echo; export QF_PROV_IBM_API_KEY
export QF_PROV_IBM_INSTANCE="<instance CRN from your console>"
python3 tools/qf_prov_verify_all.py --out my_verification.json
unset QF_PROV_IBM_API_KEY
```
The tool only calls `service.job(id)` → `status()`, `backend()`, `result()`, `inputs`. It never submits
anything. If the instance was created on quantum.cloud.ibm.com rather than cloud.ibm.com, add
`--channel ibm_quantum_platform`.

## Expected result
```
job                    layout digest   isa         decision  result
dblq0mhkbkrc73co7dqg   ghz5   match    match       settles   PASS
dbl33e56p51s73cnltvg   ghz5   match    match       settles   PASS
db8nsvob3g5c73egl760   ghz5   match    match       rejects   PASS   <- negative control: must REJECT
db97j9s24mrc7383jm50   raw    match    match       settles   PASS
db8r00tckpjs73b1i2b0   raw    match    match       settles   PASS
dbfaqmvpc3tc739n3ccg   raw    match    match       settles   PASS
OVERALL: PASS
```
Expected values live in `tools/qf_prov_manifest.json`, generated from the operator's recorded receipts in
`docs/evidence/qf_prov_01/`. Each job's digest is recomputed from the counts *IBM returns to you*:
- `ghz5` (five-circuit GHZ witness): `sha256(abi.encode(jobId, backend, uint32[8][5] counts))`, plus the GHZ
  fidelity and 95% UCB computed with the settlement contract's integer formula. Decision: settles if
  correlation ≥ 8500 bps **or** UCB < 0.
- `raw` (single Z-basis circuit): `sha256` of canonical JSON `{job_id, backend, pubs}`. Decision: population
  (00…0 + 11…1)/N ≥ 8500 bps. These runs measure a **population, not a fidelity**, and on-chain they settle
  only through the legacy path with an attester-supplied value. The manifest floors the population
  (9306 / 9257 / 9218 bps); the existing tests use rounded values (9307 / 9258). The decision is unaffected.

"isa: not checked" means IBM did not return the job's inputs to you. Report it; it is **not** a pass for
circuit identity.

## Send back
`my_verification.json` (it contains no credentials) and a note of which IBM account/identity you used. The
operator compares your digests with theirs. **Never send your API key.**

## What a PASS proves and does not prove
- **Proves:** IBM's API, as seen by an independent account, returns the same counts and the same executed
  circuits as QuantumFlex's records, and the settle/reject decisions follow from those counts.
- **Does not prove:** that a quantum processor physically produced the counts. IBM signs nothing, so IBM
  remains trusted. It also does not audit the settlement contract, and no real USDC is involved.
