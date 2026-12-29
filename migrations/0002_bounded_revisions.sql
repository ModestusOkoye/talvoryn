-- Deploy ONLY on a newly created database seeded and compared against the current
-- snapshot of the former database, which must remain intact as an archive.
CREATE TABLE IF NOT EXISTS dataset_retention (
  id INTEGER PRIMARY KEY CHECK(id=1),
  enabled INTEGER NOT NULL CHECK(enabled=1)
);
-- An existing database with multiple versions is not eligible for activation.
CREATE TRIGGER IF NOT EXISTS dataset_retention_fresh_guard
BEFORE INSERT ON dataset_retention
WHEN NOT EXISTS(SELECT 1 FROM dataset_current)
 OR EXISTS(SELECT 1 FROM dataset_versions GROUP BY name HAVING COUNT(*)>1)
 OR EXISTS(SELECT 1 FROM dataset_current c LEFT JOIN dataset_versions v
   ON v.name=c.name AND v.hash=c.hash WHERE v.hash IS NULL)
 OR EXISTS(SELECT 1 FROM dataset_versions v LEFT JOIN dataset_current c
   ON v.name=c.name AND v.hash=c.hash WHERE c.hash IS NULL)
BEGIN
  SELECT RAISE(ABORT,'Activate bounded retention only on a fresh verified cutover');
END;
-- Keep the current pointer even if older, and the three latest stored versions.
-- A fresh cutover starts with one verified version per dataset; the old D1 archive
-- is untouched. No historical observation is removed from a dataset payload.
CREATE TRIGGER IF NOT EXISTS dataset_retention_after_insert
AFTER INSERT ON dataset_current
WHEN EXISTS(SELECT 1 FROM dataset_retention WHERE id=1 AND enabled=1)
BEGIN
  DELETE FROM dataset_versions
  WHERE name=NEW.name AND hash<>NEW.hash
    AND hash NOT IN (
      SELECT hash FROM dataset_versions WHERE name=NEW.name
      ORDER BY fetched_at DESC,hash DESC LIMIT 3
    );
END;
CREATE TRIGGER IF NOT EXISTS dataset_retention_after_update
AFTER UPDATE OF hash ON dataset_current
WHEN EXISTS(SELECT 1 FROM dataset_retention WHERE id=1 AND enabled=1)
BEGIN
  DELETE FROM dataset_versions
  WHERE name=NEW.name AND hash<>NEW.hash
    AND hash NOT IN (
      SELECT hash FROM dataset_versions WHERE name=NEW.name
      ORDER BY fetched_at DESC,hash DESC LIMIT 3
    );
END;
-- No automatic activation. After complete verification of fresh DB, execute:
-- INSERT INTO dataset_retention(id,enabled) VALUES(1,1);
