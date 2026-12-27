-- Additive storage only. Existing v2 rows and reservation deadlines stay intact.
CREATE TABLE IF NOT EXISTS rider_motion (
 rider TEXT PRIMARY KEY REFERENCES fixes(rider) ON DELETE CASCADE,
 seq INTEGER CHECK(seq >= 0),
 speed_kmh REAL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS offer_terms (
 offer_id TEXT PRIMARY KEY REFERENCES offers(id) ON DELETE CASCADE,
 radius_km INTEGER NOT NULL,
 closed_reason TEXT
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS refund_requests (
 order_id TEXT PRIMARY KEY REFERENCES payments(order_id),
 requested_at REAL NOT NULL,
 resolved_at REAL,
 reference TEXT UNIQUE,
 resolved_by TEXT REFERENCES actors(id),
 CHECK((resolved_at IS NULL) = (reference IS NULL)),
 CHECK((resolved_at IS NULL) = (resolved_by IS NULL))
);
CREATE INDEX IF NOT EXISTS open_refunds ON refund_requests(requested_at)
 WHERE resolved_at IS NULL;
