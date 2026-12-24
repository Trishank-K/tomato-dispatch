-- Upgrade the original unversioned database in one transaction.
ALTER TABLE actors ADD COLUMN generation INTEGER NOT NULL DEFAULT 0;
ALTER TABLE actors ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0;
ALTER TABLE actors ADD COLUMN evaluation INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN priced_items TEXT;
CREATE TABLE menu (
 restaurant TEXT NOT NULL REFERENCES actors(id), name TEXT NOT NULL, price INTEGER NOT NULL CHECK(price>0),
 PRIMARY KEY(restaurant,name)
);
ALTER TABLE jobs ADD COLUMN failures INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN waiting INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN last_error TEXT;
CREATE TABLE dead_letters (
 order_id TEXT PRIMARY KEY REFERENCES orders(id), failures INTEGER NOT NULL, reason TEXT NOT NULL, failed_at REAL NOT NULL
);
CREATE INDEX expiry ON offers(expires) WHERE state='PENDING';
CREATE INDEX active_orders ON orders(status,rider) WHERE status IN ('READY','PICKED_UP');
CREATE INDEX sleeping ON jobs(waiting) WHERE waiting=1;
CREATE TRIGGER release_capacity AFTER UPDATE OF state ON offers
WHEN old.state IN ('PENDING','ASSIGNED') AND new.state IN ('CLOSED','EXPIRED')
BEGIN
 UPDATE jobs SET due=(julianday('now')-2440587.5)*86400,waiting=0 WHERE waiting=1;
END;
ALTER TABLE events ADD COLUMN occurred_at REAL;
DROP TRIGGER placed;
DROP TRIGGER changed;
CREATE TRIGGER placed AFTER INSERT ON orders BEGIN
 INSERT INTO events(order_id,status,paid,rider,occurred_at) VALUES(new.id,new.status,0,NULL,new.created);
END;
CREATE TRIGGER changed AFTER UPDATE OF status,paid,rider ON orders BEGIN
 INSERT INTO events(order_id,status,paid,rider,occurred_at)
 VALUES(new.id,new.status,new.paid IS NOT NULL,new.rider,(julianday('now')-2440587.5)*86400);
END;
CREATE INDEX events_age ON events(occurred_at);
CREATE INDEX history_age ON offers(expires) WHERE state IN ('EXPIRED','CLOSED');
