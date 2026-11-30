# Trace chain verification result

Run 2026-11-30 on the evidence bundles in web/public/evidence/ (byte-for-byte copies of traces/examples; sha256 verified by scripts/sync-evidence.mjs). Nothing was written by any of these commands.

## 1. Authoritative check: python -m nightshift verify-trace (read-only, file only)

```
OK run-20261129T103631Z-71fe12: 22 events, hash chain intact (file only: the database has no copy of this run, so the two copies were not compared)
OK run-20261129T103703Z-9acdcd: 26 events, hash chain intact (file only: the database has no copy of this run, so the two copies were not compared)
OK run-20261129T103708Z-3df13c: 29 events, hash chain intact (file only: the database has no copy of this run, so the two copies were not compared)
OK run-20261129T103712Z-f71762: 22 events, hash chain intact (file only: the database has no copy of this run, so the two copies were not compared)
```

## 2. Browser code path: node scripts/verify-evidence.mjs (the same web/src/lib/chain/*.ts the page uses)

```
OK     run-20261129T103631Z-71fe12: 22 events, head 01e3410f09f23353
OK     run-20261129T103703Z-9acdcd: 26 events, head da309fbcc6457101
OK     run-20261129T103708Z-3df13c: 29 events, head f447facd7cf5187c
OK     run-20261129T103712Z-f71762: 22 events, head 2dd65a04fcbd3163
ALL RUNS VERIFY: 99 events checked in the browser code path
```

## 3. Negative control (one character changed in line 5 of a COPY; every hash left alone)

```
browser code:
BROKEN run-20261129T103712Z-f71762: 22 events, head 2dd65a04fcbd3163  FAULT at index 4 seq 4: line 5 hash does not match its contents
AT LEAST ONE RUN DOES NOT VERIFY: 22 events checked in the browser code path
verify-trace:
BROKEN run-20261129T103712Z-f71762: first broken link: file at seq 4: line 5 hash does not match its contents
```

## 4. Canonicaliser parity with src/nightshift/canonical.py

```
REFUSED by design (integer beyond 2^53)  input 1e21
REFUSED by design (integer beyond 2^53)  input 123456789012345680000
PARITY: 37 of 39 values canonicalise identically in the browser code and in canonical.py; 2 integers beyond 2^53 are refused by the browser by design; 0 differ
```

## Re-run on all 7 example runs (2026-11-30, merge into main)

`main` added three example traces, so the evidence now holds 7 runs and 147 events (22, 26, 29, 22, 20, 3 and 25 events).
`python -m nightshift verify-trace <file> --file-only` was run on each copy in `web/public/evidence/` and printed `OK ... hash chain intact`
for all seven (exit 0 each). `--file-only` means the database copy was not compared. The browser check and its independent
node:crypto check read the counts from `web/public/evidence/manifest.json`, not from literals (`web/tests/snapshot-chain.spec.ts`).
The "99 events, 4 runs" figures above are the earlier result and are kept as history.
