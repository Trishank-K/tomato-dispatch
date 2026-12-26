-- Preserve reservation deadlines and start measuring new matches on upgrade.
DROP TRIGGER release_capacity;
ALTER TABLE jobs ADD COLUMN rechecking INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN misses INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN match_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN ready_at REAL;
UPDATE orders SET ready_at=changed WHERE status='READY';
ALTER TABLE orders ADD COLUMN first_attempt REAL;
ALTER TABLE orders ADD COLUMN first_offer REAL;
ALTER TABLE orders ADD COLUMN recovered_at REAL;
-- The previous release used READY -> READY without a rider only for stale recovery.
UPDATE orders SET recovered_at=(SELECT max(e.occurred_at) FROM events e
  WHERE e.order_id=orders.id AND e.status='READY' AND e.rider IS NULL)
WHERE status='READY' AND rider IS NULL AND EXISTS
  (SELECT 1 FROM events e WHERE e.order_id=orders.id AND e.status='READY' AND e.rider IS NOT NULL);
CREATE INDEX first_offers ON orders(first_offer) WHERE first_offer IS NOT NULL;

-- One generation per rider. A no-match reader can detect local supply changes
-- that committed before it acquired the writer, even across worker processes.
CREATE TABLE availability (
 seq INTEGER PRIMARY KEY AUTOINCREMENT,
 rider TEXT UNIQUE NOT NULL REFERENCES actors(id), lat REAL NOT NULL, lng REAL NOT NULL
);
