CREATE TABLE IF NOT EXISTS dataset_archive_receipts(
  name TEXT NOT NULL,
  hash TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  object_key TEXT NOT NULL,
  bytes INTEGER NOT NULL,
  verified_at TEXT NOT NULL,
  PRIMARY KEY(name,hash,fetched_at)
);
CREATE INDEX IF NOT EXISTS dataset_versions_archive_order
ON dataset_versions(name,fetched_at,hash);
