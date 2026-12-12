# Production RustFS cutover

Doco-CD watches deploy/production and reads compose.yaml. Complete the data
transfer before pushing: unlike docker-compose.yml, this stack expects a
populated bucket and does not initialize an empty one on startup.

1. Under /srv/landppt-compose create data/data-landppt-rustfs-0 owned by
   10001:10001. Never mount the MinIO data directory in RustFS.
   Provision runtime/rustfs.doco.env (root only, mode 0600) with
   RUSTFS_ACCESS_KEY and RUSTFS_SECRET_KEY matching the application's
   S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY. Keep secrets outside Git.
2. Run docker compose -f compose.yaml --profile worker config -q, then
   docker compose -f compose.yaml up -d --no-deps --wait landppt-rustfs.
   Use the private Compose network. Create the configured S3_BUCKET and
   copy the MinIO objects via S3, preserving keys, content types and metadata.
3. Pause writes on both web replicas and drain the worker. Reconcile changes
   and deletions, compare key inventories and sizes, and verify object reads.
   Confirm that the production branch has not advanced before pushing.
4. Let Doco-CD apply the release. Check both web replicas, the worker, and
   reads of existing artifacts plus a new upload before reopening traffic.
   The production manifest overrides the old endpoint in app.doco.env.
   Doco-CD retains orphans; stop the old MinIO container after verification
   and retain its data and runtime file for rollback.

For rollback, pause writes and reconcile any new RustFS changes back to
MinIO before restoring the previous production manifest and restarting MinIO.
Verify reads through both replicas before resuming traffic.
