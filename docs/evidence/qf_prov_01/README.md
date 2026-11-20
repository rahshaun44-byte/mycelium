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

## What this establishes
- IBM's API record of this job, read through a separate Reader-only credential, returns **the same counts and the same executed circuits** as the operator's saved evidence file. The saved file was not edited or fabricated after retrieval.
- IBM recorded executing exactly the GHZ circuits that the committed `tools/run_qaoa_and_ghz_kingston.py` builds (see V4a in `docs/QF_PROV_01_PROPOSAL.md`).

## What this does NOT establish
- **Independence:** the Service ID belongs to the operator's own account, so this is a check by the operator. QF-PROV-01's success criterion requires a **second, independent** principal (a different person with Reader, using their own account) to obtain the same digest.
- **Hardware origin:** IBM signs nothing (V3). This is agreement with IBM's API record, not cryptographic proof that a QPU produced the counts. IBM remains trusted.
- **The negative control** (`db8nsvob3g5c73egl760`) and other jobs were not retrieved.

## Credential handling
The key was loaded from a `600`-permission env file outside the repo into a single subshell. It never appeared in tool output (checked programmatically) or in these files. A first attempt failed at IAM sign-in (`Provided API key could not be found`) with a 43-character key, which was probably truncated in copying. The second, 44-character key succeeded. **That key was pasted into a chat session and must be treated as exposed: delete it in IBM Cloud.**

## Reproduce (any Reader principal)
```
export QF_PROV_IBM_API_KEY=<reader key>  QF_PROV_IBM_INSTANCE=<instance CRN>
venv/bin/python3 tools/qf_prov_retrieve.py --live --job-id dblq0mhkbkrc73co7dqg \
  --compare-record <path>/ibm-qaoa-ghz-kingston-20261104T211541Z/raw_acquisition.json
# expect "all_match": true and measurement_digest_sha256 = 989e851f507b95d9…
```
