# Dataset archive rollout

The Worker can archive superseded version snapshots to an account-private R2 Standard bucket. This is **off by default**. It does not read or change the full former `talvoryn-data` database. It cannot change today's dataset pointer, archived files, job state or whale evidence. It leaves at least the eight latest revisions per dataset plus the current one and does not consider anything less than 48 hours old.

## Enable only after R2 approval

1. Confirm R2 Standard is active and account usage is below the free allowances. Choose a dedicated private bucket with public access disabled. Do not start a subscription on the owner's behalf without approval.
2. Apply migration 0002 only to the active D1 database. Keep the existing Worker settings and add an R2 binding named `DATASET_ARCHIVE`. Do not deploy the example config without first resolving the active D1 ID.
3. Add the `47 * * * *` and `57 * * * *` triggers alongside the three existing triggers. Set `TALVORYN_ARCHIVE_MODE=copy`. Verify execution in the Worker and inspect `/api/health` for `dataset-archive`. Inspect the private bucket and verify a compressed archive can be restored. Nothing is pruned in copy mode.
4. Only after a successful live copy and restoration test, switch to `TALVORYN_ARCHIVE_MODE=prune`. Every removal from active D1 requires an exact archive readback and rechecks that the row is not current and is older than at least eight versions. Disable by clearing the mode. Do not delete the original database or archived objects.

The copy has an 8 GB local budget and flags when active D1 reaches 300 MB. These are not account-wide Cloudflare billing caps. Check the health result for storage warnings and budget pauses. The public health result contains aggregate counters only. A deployment should establish whether the Cloudflare runtime can handle the batch comfortably; local tests alone cannot certify this.
