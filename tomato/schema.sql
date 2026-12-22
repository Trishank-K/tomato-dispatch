CREATE TABLE IF NOT EXISTS actors (
 id TEXT PRIMARY KEY,
 role TEXT NOT NULL CHECK(role IN ('customer','rider','restaurant','admin')),
 capacity INTEGER NOT NULL DEFAULT 0,
 lat REAL, lng REAL
);

-- One current fix per rider. The R-tree holds bounding points only.
CREATE TABLE IF NOT EXISTS fixes (
 key INTEGER PRIMARY KEY, rider TEXT UNIQUE NOT NULL REFERENCES actors(id),
 lat REAL NOT NULL, lng REAL NOT NULL, seen REAL NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS geo USING rtree(key,min_lat,max_lat,min_lng,max_lng);
CREATE TRIGGER IF NOT EXISTS insert_geo AFTER INSERT ON fixes BEGIN
 INSERT INTO geo VALUES(new.key,new.lat,new.lat,new.lng,new.lng);
END;
CREATE TRIGGER IF NOT EXISTS update_geo AFTER UPDATE ON fixes
WHEN old.lat<>new.lat OR old.lng<>new.lng BEGIN
 UPDATE geo SET min_lat=new.lat,max_lat=new.lat,min_lng=new.lng,max_lng=new.lng WHERE key=new.key;
END;
CREATE TRIGGER IF NOT EXISTS delete_geo AFTER DELETE ON fixes BEGIN
 DELETE FROM geo WHERE key=old.key;
END;

CREATE TABLE IF NOT EXISTS orders (
 id TEXT PRIMARY KEY,
 customer TEXT NOT NULL REFERENCES actors(id), restaurant TEXT NOT NULL REFERENCES actors(id),
 idem TEXT NOT NULL, payload TEXT NOT NULL,
 total INTEGER NOT NULL CHECK(total>0), paid REAL,
 lat REAL NOT NULL, lng REAL NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED','CANCELLED')),
 rider TEXT REFERENCES actors(id),
 created REAL NOT NULL, changed REAL NOT NULL, assigned REAL,
 UNIQUE(customer,idem),
 CHECK(status IN ('PLACED','CANCELLED') OR paid IS NOT NULL),
 CHECK(status NOT IN ('PICKED_UP','DELIVERED') OR rider IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS route ON orders(rider,status);
CREATE INDEX IF NOT EXISTS oldest_open ON orders(created)
 WHERE status NOT IN ('CANCELLED','DELIVERED');

-- Persist workflow edges in the same commit as the order. GPS remains latest-only.
CREATE TABLE IF NOT EXISTS events (
 seq INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
 status TEXT NOT NULL, paid INTEGER NOT NULL, rider TEXT
);
CREATE INDEX IF NOT EXISTS stream ON events(order_id,seq);
CREATE TRIGGER IF NOT EXISTS placed AFTER INSERT ON orders BEGIN
 INSERT INTO events(order_id,status,paid,rider) VALUES(new.id,new.status,0,NULL);
END;
CREATE TRIGGER IF NOT EXISTS changed AFTER UPDATE OF status,paid,rider ON orders BEGIN
 INSERT INTO events(order_id,status,paid,rider)
 VALUES(new.id,new.status,new.paid IS NOT NULL,new.rider);
END;
CREATE TABLE IF NOT EXISTS payments (
 event TEXT PRIMARY KEY, order_id TEXT UNIQUE NOT NULL REFERENCES orders(id), received REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
 order_id TEXT PRIMARY KEY REFERENCES orders(id), due REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS wakeup ON jobs(due);
CREATE TABLE IF NOT EXISTS offers (
 id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
 rider TEXT NOT NULL REFERENCES actors(id), expires REAL NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('PENDING','ASSIGNED','EXPIRED','CLOSED'))
);
CREATE UNIQUE INDEX IF NOT EXISTS single_offer ON offers(order_id)
 WHERE state IN ('PENDING','ASSIGNED');
CREATE INDEX IF NOT EXISTS capacity ON offers(rider,state,expires);
CREATE INDEX IF NOT EXISTS attempts ON offers(order_id,rider,expires);
CREATE TRIGGER IF NOT EXISTS reserve BEFORE INSERT ON offers
WHEN (SELECT count(*) FROM offers WHERE rider=new.rider AND state IN ('PENDING','ASSIGNED'))
 >= (SELECT capacity FROM actors WHERE id=new.rider) BEGIN
 SELECT RAISE(ABORT,'rider full');
END;
CREATE TRIGGER IF NOT EXISTS assignment BEFORE UPDATE OF rider ON orders
WHEN new.rider IS NOT NULL AND (old.rider IS NOT NULL OR NOT EXISTS (
 SELECT 1 FROM offers WHERE order_id=new.id AND rider=new.rider AND state='ASSIGNED'
)) BEGIN
 SELECT RAISE(ABORT,'assignment requires an exclusive reservation');
END;
