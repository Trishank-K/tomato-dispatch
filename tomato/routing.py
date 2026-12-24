import itertools
import math


def distance(a, b, x, y):
    dlat, dlng = math.radians(x - a), math.radians(y - b)
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(a))
        * math.cos(math.radians(x))
        * math.sin(dlng / 2) ** 2
    )
    return 12742 * math.asin(min(1, math.sqrt(h)))


def plan(db, rider, fix):
    """Shortest feasible sequence for up to two orders. Pickups precede their drops."""
    stops = []
    for o in db.execute(
        """SELECT o.id,o.status,o.lat,o.lng,a.lat x,a.lng y
        FROM orders o JOIN actors a ON a.id=o.restaurant
        WHERE rider=? AND status IN ('READY','PICKED_UP') ORDER BY o.assigned,o.id""",
        (rider,),
    ):
        if o["status"] == "READY":
            stops.append((o["id"], "pickup", o["x"], o["y"]))
        stops.append((o["id"], "dropoff", o["lat"], o["lng"]))

    return optimize(stops, fix)


def optimize(stops, fix):
    def priced(sequence):
        lat, lng = fix["lat"], fix["lng"]
        seconds = 0
        result = []
        for oid, action, x, y in sequence:
            # 22 km/h, 25% road detour, 45s service time per stop
            seconds += distance(lat, lng, x, y) * 1.25 * 3600 / 22 + 45
            result.append(
                {
                    "order_id": oid,
                    "action": action,
                    "lat": x,
                    "lng": y,
                    "eta_seconds": math.ceil(seconds),
                }
            )
            lat, lng = x, y
        return seconds, result

    if len(stops) > 4:
        return priced(stops)[1]

    def legal(seq):
        pickup = {
            oid: i for i, (oid, action, *_) in enumerate(seq) if action == "pickup"
        }
        return all(
            pickup.get(oid, -1) < i
            for i, (oid, action, *_) in enumerate(seq)
            if action == "dropoff"
        )

    sequences = filter(legal, itertools.permutations(stops))
    return min(map(priced, sequences), key=lambda pair: pair[0])[1]
