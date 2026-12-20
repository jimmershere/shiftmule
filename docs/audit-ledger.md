# Immutable audit ledger

ShiftMule keeps a tamper-evident record of what it did in
`.shiftmule/audit/ledger.jsonl` — one JSON object per line, human-greppable, with
two cryptographic structures layered over it (pure stdlib `hashlib`/`hmac`, no
new dependencies).

## What it guarantees

- **Hash chain** — every entry binds the previous entry's hash, so editing or
  deleting any past entry breaks every entry after it. `shiftmule audit verify`
  walks the file and reports the first divergence.
- **Merkle tree** (RFC 6962-style domain separation) over the per-entry leaf
  hashes — a single root fingerprints the whole log, and `shiftmule audit prove`
  produces an O(log n) inclusion proof for one run that verifies against that
  root without shipping the whole ledger.
- **Optional HMAC signing** — with `--hmac-key-ref` (a secret reference, never a
  literal), entries/receipts are signed for authenticity. The key is resolved in
  memory; only signatures are ever written or sent.

The ledger stores **summaries**, not secrets: each deploy appends a
`deploy_run` event carrying the run id, plan id, rc, and the **SHA-256 of the
already-scrubbed `run.json`**. It is content-addressed to the artifact — it
indexes runs, it never duplicates or leaks their contents.

## Commands

```bash
shiftmule audit verify                 # recompute chain + Merkle root; nonzero on tamper
shiftmule audit root                   # print merkle root, chain head, entry count
shiftmule audit show --limit 20        # recent entries
shiftmule audit prove --run-id <id>    # inclusion proof for a run (or --seq N)
shiftmule audit emit --to https://collector/receipts [--hmac-key-ref env://KEY]
shiftmule audit pack --change CHG-10482   # one HTML evidence pack for a change
```

`audit verify` and `audit emit` accept `--hmac-key-ref` to also check/sign with
HMAC. `audit emit` is the **outbound** half: it POSTs a signed receipt
(`{merkle_root, head, count, generated_at, sig}`) to a collector over HTTPS — the
control node publishes its audit root; nothing inbound is required on endpoints.
`--dry-run` prints the receipt instead of sending it.

## What a playbook event holds

```json
{"kind": "playbook_run", "run_id": "20261220T123747Z-run", "playbook": "yard6-baseline",
 "rc": 0, "dry_run": false, "mode": "apply", "hosts": 6, "run_json_sha256": "…",
 "change": "CHG-10482", "needs": ["rsync", "sha256sum", "systemctl"],
 "applied": ["ol8", "ol9", "rocky9", "ubuntu24", "debian12"],
 "skipped": [{"host": "alpine320", "why": "missing rsync, systemctl"}], "failed": []}
```

`change`, `needs`, `applied`, `skipped` and `failed` are present only when the
run was given `--change` or the playbook declares `needs:`; an older event and
a new one without them have the same shape. They are host names and reasons.
No event holds task output. `shiftmule yard census` appends a `yard_census`
event with the host count and the SHA-256 of the postcards file.

`shiftmule audit pack --change ID` verifies the chain, then writes one HTML file
from the events carrying that id and their run records. It will not write a
pack from a ledger that does not verify, and it names, rather than quotes, a
run record whose hash no longer matches. See [Yard](yard.md#evidence-pack).

## How it ties together

- The deploy runner appends a ledger entry after writing `run.json`
  (best-effort: a ledger failure never fails a good deploy).
- Because `run.json` is already secret-scrubbed, and the ledger only stores its
  hash, the "secrets never at rest" guarantee extends cleanly to the audit
  trail.
- The n8n workflow's "emit audit receipt" node and a Semaphore post-task hook
  can both call `shiftmule audit emit`, so the receipt flows to whatever collector
  or webhook the operator runs.
