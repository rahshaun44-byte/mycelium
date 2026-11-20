# Errata: `tests/fixtures/evidence_ledger.jsonl`

The ledger entries are hash-chained (`prev_hash`, `entry_hash`) and this fixture is an excerpt (entries 38
and 41) of a source ledger that is not in the repository. **The entries are left byte-for-byte unchanged**
so their hashes stay valid. This sidecar corrects how one field must be read. Added 2026-11-19.

## `bell_correlation` is a measurement population, not a correlation or fidelity
| Entry | Job | Backend | Circuit | Stored `bell_correlation` | What it actually is |
|---|---|---|---|---|---|
| 38 | `db97j9s24mrc7383jm50` | ibm_marrakesh | 1 three-qubit GHZ circuit, Z basis, 1024 shots | 0.9307 | GHZ population (000 + 111) / 1024 = (486 + 467) / 1024 |
| 41 | `dbfaqmvpc3tc739n3ccg` | ibm_fez | 1 two-qubit Bell circuit, Z basis, 256 shots | 0.9219 | Bell population (00 + 11) / 256 = (130 + 106) / 256 |

- Entry 38 is a **GHZ** experiment (`experiment_name: GHZ_3Q_Entanglement`), so "bell" is also a misnomer there.
- A single Z-basis circuit cannot measure state fidelity (that needs X/Y parity circuits, as in the
  ibm_kingston five-circuit witness runs) or a CHSH-type correlation. Statements such as "93.07% GHZ
  fidelity" are incorrect and should read "93.07% GHZ population".
- Consumers that read `bell_correlation` (e.g. `tests/test_circle_usdc_settlement.py`) keep working. Their
  human-readable labels were corrected.

## Provenance check
The counts in both entries were re-retrieved from IBM's API (read-only, Reader Service ID) and **match
exactly**. Evidence: `docs/evidence/qf_prov_01/` on branch `qf-prov-01`.
