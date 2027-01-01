# Mobile Number Pattern Search Engine

One-page React application for searching an inventory of 10–12-digit numbers and holding a match for five minutes. FastAPI serves the search API and the compiled React UI from the same origin. The demo uses synthetic inventory.

[Live demo](https://mobile-number-search.vercel.app/) · [Hosted inventory health](https://mobile-number-search.vercel.app/health)

![Hosted architecture showing FastAPI, bitmap search, and durable holds in Turso](docs/architecture.svg)

## Run the demo

Use Python 3.13 and Node.js 24. Run these commands from the repository root in PowerShell.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/Scripts/python -m backend.catalog --synthetic 100000 --db data/demo.sqlite
.venv/Scripts/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8025
```

On macOS or Linux, use `.venv/bin/python`. After the catalog is built, reuse it on later runs. Set `MOBILE_SEARCH_DB` to use a different catalog. Open [Number Search](http://127.0.0.1:8025/) or [Swagger UI](http://127.0.0.1:8025/docs).

In the browser, choose a sample pattern or enter your own. Add alternatives, apply a range and availability filter, and use the sort menu to compare matching numbers. The results header shows the total number of matching numbers across pages and the time the browser took to receive the response. Select **Hold** to remove a number from fresh search results and see the countdown in **Your holds**.

For development, keep FastAPI running and run `npm --prefix frontend run dev` in a second terminal. Vite proxies API requests to port 8025. Set `SEARCH_API_URL` when using a different API address.

### Try the API directly

1. Run `POST /search` with `{"patterns":["XXXXX00000"],"limit":10}`. An empty request object browses available inventory.
2. Call `POST /sessions` and paste the returned token into **Authorize** in Swagger.
3. Copy a result's ID into `POST /numbers/{id}/hold` and supply an `Idempotency-Key` such as `demo-1`. The response includes the server's UTC expiry.
4. Repeat the search to see the held result disappear. Use the same token and key to retry the original hold, or use a new session to see the same ID return HTTP 409.

## Search behavior

| Input | Behavior |
| --- | --- |
| 10 characters in `auto` scope (default) | Match the rightmost ten digits. This lets users search a national number without knowing whether the inventory includes a country code. |
| 11 or 12 characters in `auto` scope | Match every position of a stored number with exactly that length. The brief's `X9X9X9X9X9X` is a valid 11-digit query. |
| `full` scope | Every pattern matches only stored numbers of that exact length. |
| Multiple patterns | Match any pattern, deduplicate, then apply inclusive range and inventory status filters. `X` or `x` matches exactly one digit. |
| Number range | Compare numeric values of the full stored numbers. Leading zeros remain visible and are preserved for pattern matching. |
| Availability | Filter by the inventory's base status. Every result page hides active holds, including when the caller requests all statuses. |
| Sorting | Number ascending or descending, available first, or longest consecutive repeated-digit run first. Numeric value and length break ties in group sorts. |
| Pagination | Send the returned `next_cursor` with the same criteria. Each page reads current holds, so expired holds may reappear when the search is restarted. |
| Total matches | Send `"include_total": true` to get `total_results` across all pages. It applies the search filters, counts overlapping patterns once, and excludes active holds. The bitmap index counts inventory candidates, and the expiry index restricts the hold adjustment to active records. |

CSV imports take a `number,available` header and a status of `0` or `1`. Numbers are ASCII digits with an optional leading `+`. Use `--default-country-code 91` to turn bare 10-digit values into 12-digit inventory identities when the supplier confirms the calling code. A one-digit calling code is also supported. Conflicting and duplicate canonical entries fail the import. Without a configured code, inventory identity is the full stored string. The importer cannot safely infer that two representations refer to the same physical number. The rightmost-ten rule is a search convention for this dataset.

## Architecture and limits

- **FastAPI + APSW + SQLite WAL.** The API uses eight reusable reader connections and one dedicated writer connection per process. SQLite allows concurrent read snapshots and serializes the short hold writes. A guarded transaction checks eligibility and commits before returning success. Expired holds are reusable without cleanup. One row per inventory ID keeps expired records bounded by inventory size.
- **PyRoaring.** The importer stores up to 120 digit-position bitmaps with the catalog, along with length, status and repeat-run bitmaps. Search intersects the sets for each pattern, unions alternatives and bounds the ordered IDs with the numeric B-tree. It checks live holds by primary key and stops after one page plus one visible result. Precomputed groups cover availability and pattern sorting.
- **Stable inventory.** Build a new catalog offline. The bitmap snapshot and inventory rows share a database and IDs. Keep the same catalog file while serving traffic. Live inventory replacement and hold migration are outside this backend slice.
- **Deployment.** The cloud configuration runs FastAPI and React on Vercel with durable Turso storage in Mumbai. Local development still uses SQLite. The demo sessions are anonymous bearer credentials used to distinguish clients and replay requests. See the [deployment notes](docs/turso-vercel.md).

## Tests and load check

```powershell
.venv/Scripts/python -m pip install -r backend/requirements-dev.txt
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m backend.catalog --synthetic 9000000 --db data/full-demo.sqlite
$env:MOBILE_SEARCH_DB = (Resolve-Path data/full-demo.sqlite).Path
.venv/Scripts/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8025 --no-access-log
```

In a second terminal with k6 installed, run `k6 run benchmarks/mixed_load.js`. The driver schedules 100 searches/s and 60 hold attempts/s on distinct eligible IDs. The success checks distinguish completed operations from conflicts and errors. For repeat runs within five minutes, pass a disjoint `-e HOLD_OFFSET=100000` (a multiple of 20) or wait for expiry. Use `-e BASE_URL=http://127.0.0.1:8026` if the API is running on port 8026.

The tests compare search pages against a reference matcher, verify index use for range and candidate lookups, and race two sessions against the same ID. They also verify that the winning hold persists across an app restart and expires at the expected time.

### Browser tests

Run from the repository root after installing frontend and Python dependencies.

```powershell
cd frontend
npx playwright install chromium
$env:E2E_PYTHON = (Resolve-Path ../.venv/Scripts/python.exe).Path
npm run test:e2e
```

The browser suite creates a temporary SQLite catalog, serves the production UI in FastAPI, and covers filtering, validation, sorting, pagination, the two-session hold race, retry after a lost response, countdown and mobile accessibility. Set `E2E_BROWSER=chrome` to use a local Chrome installation.

See the [benchmark report](docs/benchmark.md) for measured local throughput, latency, and test limits.
See the [interview walkthrough](docs/interview-demo.md) for a three-minute product demo and a STAR answer.
