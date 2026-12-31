# Backend benchmark

## Setup

- Nine million deterministic synthetic inventory records across 10, 11, and 12 digits. The database was about 658 MiB before the workload. Serialized search bitmaps occupied about 71 MiB inside it.
- One Uvicorn process with eight SQLite reader connections and one dedicated writer. SQLite WAL used full durability for each successful hold.
- Windows workstation with a 12th Gen Intel Core i5-1235U, 12 logical processors, 16 GB RAM, and an NVMe SSD. The API and load generator ran on the same machine over loopback.
- Search traffic included prefix, suffix, separated positions, missing exact numbers, all-wildcard pages, later pages, ranges, and alternative sort orders. Hold traffic targeted distinct eligible IDs to measure successful writes. The same-number race was tested separately.

## What changed

The initial 90-second HTTP run used a Python load driver and opened SQLite connections per request. It completed about 63 searches/s and 51 holds/s with dropped work. Reusing database connections reduced overhead. A 20-second trial then completed 2,000 searches and 1,200 holds without drops; a longer Python-driver trial still dropped work. The final run used k6 with independent constant-arrival-rate scenarios and verifies success counts and dropped iterations directly.

## Final result

The 60-second run with k6 2.4.0 scheduled 100 searches/s alongside 60 holds/s. It completed 9,602 successful operations in total with zero failed checks, HTTP failures or dropped iterations.

| Operation | Scheduled rate | Median | p95 | p99 |
| --- | ---: | ---: | ---: | ---: |
| Search | 100/s | 1.41 ms | 4.58 ms | 6.65 ms |
| Successful hold | 60/s | 1.98 ms | 5.15 ms | 7.34 ms |

## Reproducing the run

Build a fresh nine-million-record catalog using the README instructions, then run the benchmark against it.

```powershell
k6 run -e DURATION=60s benchmarks/mixed_load.js
```

Use a disjoint hold offset when rerunning against a catalog with active holds. See the README for the options.

The result covers a local synthetic workload. A longer soak test on the intended Linux host is still required for a deployment capacity claim. The automated expiry test advances the server clock to test the boundary without sleeping. A live HTTP race returned one success and one conflict and verified that search immediately hid the held number.
