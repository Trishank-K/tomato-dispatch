import itertools
import math
from functools import lru_cache

DEFAULT_KMH = 22


def distance(a, b, x, y):
    dlat, dlng = math.radians(x - a), math.radians(y - b)
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(a))
        * math.cos(math.radians(x))
        * math.sin(dlng / 2) ** 2
    )
    return 12742 * math.asin(min(1, math.sqrt(h)))


def estimate_speed(previous, lat, lng, seen):
    """Smooth plausible motion only. Device clocks never affect travel estimates."""
    elapsed = seen - previous["seen"]
    prior = previous["speed_kmh"]
    if elapsed < 2:
        return prior
    km = distance(previous["lat"], previous["lng"], lat, lng)
    sample = km * 3600 / elapsed
    if km < 0.008 or sample > 80:
        return prior
    return 0.7 * (prior or DEFAULT_KMH) + 0.3 * min(45, max(6, sample))


def latest_fix(db, rider):
    return db.execute(
        """SELECT f.*,m.speed_kmh FROM fixes f
        LEFT JOIN rider_motion m ON m.rider=f.rider WHERE f.rider=?""",
        (rider,),
    ).fetchone()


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

    return optimize(stops, fix, fix["speed_kmh"])


def optimize(stops, fix, speed_kmh=None):
    # Admission uses a fixed reference speed. Live routes include the GPS estimate.
    speed = speed_kmh or DEFAULT_KMH

    def priced(sequence):
        lat, lng = fix["lat"], fix["lng"]
        seconds = 0
        result = []
        for oid, action, x, y in sequence:
            # 25% road detour, 45s service time per stop
            seconds += distance(lat, lng, x, y) * 1.25 * 3600 / speed + 45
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

    if len(stops) < 2:
        return priced(stops)[1]
    # Compare routes by travel distance. Service time is constant for a given
    # set of stops. Materialize full ETA records only for the winning sequence.
    picks = {oid: i for i, (oid, action, *_) in enumerate(stops) if action == "pickup"}
    constraints = tuple(
        (picks[oid], i)
        for i, (oid, action, *_) in enumerate(stops)
        if action == "dropoff" and oid in picks
    )
    options = permutations(len(stops), constraints)
    if len(options) == 1:
        return priced([stops[i] for i in options[0]])[1]
    points = [(lat, lng) for _, _, lat, lng in stops] + [(fix["lat"], fix["lng"])]
    edges = {}

    def cost(seq):
        prev = -1
        total = 0
        for i in seq:
            edge = (min(prev, i), max(prev, i))
            if edge not in edges:
                edges[edge] = distance(*points[prev], *points[i])
            total += edges[edge]
            prev = i
        return total

    best = min(options, key=cost)
    return priced([stops[i] for i in best])[1]


@lru_cache(maxsize=64)
def permutations(n, constraints):
    return tuple(
        seq
        for seq in itertools.permutations(range(n))
        if all(seq.index(a) < seq.index(b) for a, b in constraints)
    )
