# Vercel and Turso deployment

Vercel serves the React UI and runs FastAPI in Mumbai (`bom1`). Turso's Mumbai primary (`aws-ap-south-1`) holds the complete catalog and the live reservations. The function bundles the immutable bitmap index and catalog metadata. Search looks up candidate numbers and active holds in Turso. The server verifies the bundle and remote catalog share the same generation and inventory size.

A hosted hold batch uses one SQL statement. Each entry inserts the unique number ID or replaces an expired hold. Two requests from different sessions cannot both claim a live hold. The expiry comes from the database clock. Replaying a successful request in the same session returns its existing expiry.

Turso reported that its database connection limit was exceeded during the original hosted load test. The API now groups up to 16 overlapping reads per function instance and closes their shared Turso stream in the same network request. It groups up to 16 eligible hold attempts in one atomic write and bounds the HTTP pool and retries on connection contention. The inventory table and catalog generation stay the same.

A new function instance opens the catalog metadata first and decodes bitmaps on demand. Cloud hold handlers wait asynchronously for their batched results, leaving the synchronous worker pool available for searches. The read pipeline checks the generation in the same call, and the atomic hold statement checks the generation before writing.

## Preparing deployment files

1. Build the React frontend with `npm --prefix frontend ci` and `npm --prefix frontend run build`.
2. Take a consistent SQLite snapshot with SQLite's backup API. Make the bitmap bundle from the same snapshot with `python deploy/vercel/export_index.py <snapshot> <staging>/catalog-index.sqlite`. Import the full snapshot into the Turso group in Mumbai.
3. Use a staging directory containing the files in this directory (except `export_index.py`), the `backend` Python modules, `backend/requirements.txt` copied to its root, and the compiled `frontend/dist` files. Copy the compiled frontend to `public/` so Vercel can serve it as static assets.
4. Link the existing Vercel project. Add `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` to its production environment as server-side variables. Use a database-specific token with `catalog:data_read`, `inventory:data_read`, and `holds:data_read,data_add,data_update`.
5. Before deploying total counts to an existing Turso catalog, run `CREATE INDEX IF NOT EXISTS holds_expiration ON holds (expires_ms);` on the Mumbai database. New catalog imports include the index. It lets a total count skip expired reservations without changing catalog rows or hold expiry.
6. Deploy with `vercel deploy --prod --skip-domain`. Confirm `/health` reports `storage: "turso"` and an inventory size of `9000000`. Test search and reservation before running `vercel promote`.

The [original load benchmark](benchmark.md) used local SQLite. The hosted configuration uses a remote database and has its own free-tier usage limits.

## Hosted throughput retest

The original hosted diagnostic returned HTTP 503 for 78 of 249 hold attempts. A direct Turso reproduction returned `Database connections limit exceeded, try to reduce concurrency`. After batching, a 60-second target run stopped at about 55 seconds when the load generator dropped 114 iterations. The API returned HTTP 200 for all 5,417 searches and 3,070 holds it completed. Search p95 was 216 ms and hold p95 was 736 ms.

A separate 45-second run completed 4,501 searches and 2,637 holds with no HTTP errors. The hold target for that run was 2,700.

The final live run used a 20-second warm-up and ramp, followed by a 60-second measured interval at 100 searches and 60 holds per second. The measured interval completed 6,001 successful searches and 3,600 successful holds. Search p95 was 171 ms and hold p95 was 406 ms. Across both intervals, k6 recorded zero dropped iterations and zero HTTP failures. This demonstrates the workload after warm-up within the free-tier quotas. The earlier runs show that a sudden spike can still back up holds.

### Cold-start retest

After the startup changes, the first application traffic on a newly promoted deployment was a 60-second constant-arrival-rate run at 100 searches and 60 holds per second. Session and cursor fixtures came from the previous deployment. There was no health request, search preflight, or traffic ramp against the new deployment. Vercel logs confirmed new instances initialized on the benchmark requests.

All 6,000 searches and 3,600 holds succeeded, with zero dropped iterations and zero HTTP failures. Search p95 was 217 ms and hold p95 was 967 ms, including startup. The test stayed within the existing free plans. This measures a burst on fresh Vercel instances against the existing Turso database.

The connection fix was deployed to the existing Vercel URL. A live race after deployment still returned one success and one conflict, a retry returned the original expiry, and a fresh search excluded the held number. The nine-million-record catalog was unchanged.

## Production verification

The [public Vercel URL](https://mobile-number-search.vercel.app/) was verified with the laptop API and tunnel both stopped. A direct Turso count returned exactly 9,000,000 inventory rows. Two browser sessions raced for the same number and received HTTP 200 and 409. A retry preserved the original expiry. The number stayed hidden until the live five-minute hold expired, then came back in search and could be held by the second session.

The database occupied 691 MB of the 5 GB Turso free allowance at cutover. Turso overages were disabled.
