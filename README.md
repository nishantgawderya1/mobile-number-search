# Mobile Number Pattern Search Engine

One-page inventory search for ten-digit mobile numbers. Find numbers by fixed digits and wildcards, filter and sort the results, then select a number to hold it for five minutes.

![Architecture showing the React app, FastAPI search and hold flows, bitmap index, and SQLite](docs/architecture.svg)

## Stack

| Layer | Choice |
| --- | --- |
| Frontend | React, TypeScript, Vite |
| API | Python, FastAPI |
| Search index | PyRoaring digit-position bitmaps and SQLite B-tree indexes |
| Persistence | SQLite in WAL mode |
| Hosting | One Linux VM with persistent SSD storage |
| Load testing | k6 |

## Search

1. Accept one or more ten-character patterns containing ASCII digits and `X`. Normalize lowercase `x`, preserve leading zeros, and validate inclusive range bounds.
2. Use indexed ranges for prefix-only queries. For arbitrary positions, intersect one bitmap per fixed digit. Union and deduplicate alternative patterns, then apply number range and inventory status filters. Browse the ordered inventory index for an all-wildcard search.
3. Check current holds in SQLite within the page's read snapshot. Continue through candidates until the page is full or the matches are exhausted.
4. Return a cursor tied to the filters and sort order, with the last sort value and a unique number tie-breaker. Use an index-backed traversal or a bounded candidate strategy for each supported sort and benchmark both broad and narrow queries.

Build the 100 position/digit bitmaps from a versioned inventory import. Keep bitmap IDs aligned with the SQLite inventory and load only a matching version. SQLite owns current inventory status and holds.

## Five-minute holds

- A selection sends a write request with a retry key. In a short SQLite transaction, verify eligibility and create or replace an expired hold. The number is unique in the holds table. Return success and the original server expiry after commit, including for a retry of the same successful request within the hold window.
- Concurrent selections for the same number produce one winner. A competing request receives HTTP 409 and refreshes the affected result. Treat database contention as a retryable service error.
- A fresh search hides any hold with an expiry later than the server's current time. The countdown displays the expiry returned by the API. A hold becomes eligible again at expiry without waiting for cleanup. An already loaded page may be stale, so selection always rechecks eligibility.

## Proposed product defaults

- The brief's `X9X9X9X9X9X` has 11 characters. Use ten digits and `X9X9X9X9X9` pending confirmation.
- Alternative patterns use OR. Range and status filters apply to the combined results.
- Default to available inventory. Hide active holds under every status filter.
- Support number order and availability-first order. Confirm the meaning of pattern ranking before implementing it.

## Verification targets

- Seed nine million synthetic inventory records. Sustain 100 searches/s alongside 60 hold attempts/s and report successful holds separately from conflicts.
- Measure p95/p99 latency, errors, dropped iterations, and SQLite contention on the intended host. Include broad inputs, skewed digit distributions, and later pages.
- Verify a single winner under contention, expiry across restart, retry behavior, and indexed results against a reference matcher.

## Planned layout

| Path | Purpose |
| --- | --- |
| `frontend/` | React page with pattern rows, filters, results, and hold countdown |
| `backend/` | FastAPI, search, SQLite migrations, and holds |
| `benchmarks/` | Synthetic data generation and k6 workloads |
| `docs/` | Architecture diagram |

This repository contains the design scaffold. The application, deployment, and performance measurements are pending.
