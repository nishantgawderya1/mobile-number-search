# Vercel and Turso deployment

Vercel serves the React UI and runs FastAPI in Mumbai (`bom1`). Turso's Mumbai primary (`aws-ap-south-1`) holds the complete catalog and the live reservations. The function bundles the immutable bitmap index and catalog metadata. Search looks up candidate numbers and active holds in Turso. The server verifies the bundle and remote catalog share the same generation and inventory size.

A hosted hold uses one SQL statement. It inserts the unique number ID or replaces an expired hold. Two requests from different sessions cannot both claim a live hold. The expiry comes from the database clock. Replaying a successful request in the same session returns its existing expiry.

## Preparing deployment files

1. Build the React frontend with `npm --prefix frontend ci` and `npm --prefix frontend run build`.
2. Take a consistent SQLite snapshot with SQLite's backup API. Make the bitmap bundle from the same snapshot with `python deploy/vercel/export_index.py <snapshot> <staging>/catalog-index.sqlite`. Import the full snapshot into the Turso group in Mumbai.
3. Use a staging directory containing the files in this directory (except `export_index.py`), the `backend` Python modules, `backend/requirements.txt` copied to its root, and the compiled `frontend/dist` files. Copy the compiled frontend to `public/` so Vercel can serve it as static assets.
4. Link the existing Vercel project. Add `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` to its production environment as server-side variables. Use a database-specific token with `catalog:data_read`, `inventory:data_read`, and `holds:data_read,data_add,data_update`.
5. Deploy with `vercel deploy --prod --skip-domain`. Confirm `/health` reports `storage: "turso"` and an inventory size of `9000000`. Test search and reservation before running `vercel promote`.

The [original load benchmark](benchmark.md) used local SQLite. The hosted configuration uses a remote database and has its own free-tier usage limits.

## Production verification

The [public Vercel URL](https://mobile-number-search.vercel.app/) was verified with the laptop API and tunnel both stopped. A direct Turso count returned exactly 9,000,000 inventory rows. Two browser sessions raced for the same number and received HTTP 200 and 409. A retry preserved the original expiry. The number stayed hidden until the live five-minute hold expired, then came back in search and could be held by the second session.

The database occupied 691 MB of the 5 GB Turso free allowance at cutover. Turso overages were disabled.
