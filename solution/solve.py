"""Calibrate and book the highest-scoring legal itinerary through the public portals."""

import json
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import dataclass
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from itertools import permutations
from time import perf_counter
from urllib.parse import urlsplit

import numpy as np

COMMUNITY = "http://localhost:8081"
BOOKING = "http://localhost:8082"
SLOTS = ("transport", "am_spot", "lunch", "pm_spot", "dinner", "hotel")
SLOT_CODES = (None, "AM", "LUNCH", "PM", "DINNER", "HOTEL")
KINDS = ("transport", "spot", "restaurant", "spot", "restaurant", "hotel")
FATIGUE_FIELDS = ("fatigue_per_unit", "bus_motion_fatigue", "hotel_change_fatigue", "walk_excess_slope")

# Human readings of the group album, tied to the live captions and vendor names.
# The older islet brochure (12) is superseded by the bridge closure in photo 13.
PHOTO_RED_FLAGS = {
    "photo_01.png": ("东湾灯塔", "悬崖灯塔"),
    "photo_02.png": ("玻璃孤岛", "玻璃孤岛"),
    "photo_03.png": ("石板塔寺", "石板高塔寺"),
    "photo_04.png": ("渔港老字号", "渔港老字号"),
    "photo_05.png": ("百年糖水坊", "百年油酥糖水坊"),
    "photo_06.png": ("海景民宿", "悬崖梯田海景民宿"),
    "photo_09.png": ("河边木楼", "临河木楼"),
    "photo_10.png": ("南岸鱼面", "南岸鲜鱼手工面馆"),
    "photo_11.png": ("老街瓦煲", "古镇陶罐瓦煲坊"),
    "photo_13.png": ("芦苇沙洲", "芦苇沙洲"),
}
CHAT_RED_FLAGS = (
    ("G3", "渡轮、快艇一程也不行", "东湾客渡"),
    ("G1", "山地接驳小巴底盘高，没有轮椅坡道", "山地接驳小巴"),
    ("G1", "车上没有轮椅跳板", "铛铛车"),
    ("G4", "醉香红烧馆，黄酒菜和猪肉菜就在同个灶上做", "醉香红烧馆"),
    ("G6", "水巷阁楼客栈我问到老板了", "水巷阁楼客栈"),
)


def identify_unsafe(items, messages, photos):
    captions = {photo["photo"]: photo["caption"] for photo in photos}
    vendor_names = set()
    for filename, (caption, vendor) in PHOTO_RED_FLAGS.items():
        assert caption in captions[filename], f"Album caption changed for {filename}"
        vendor_names.add(vendor)
    for guest, evidence, vendor in CHAT_RED_FLAGS:
        assert any(msg["guest"] == guest and evidence in msg["text"] for msg in messages), evidence
        vendor_names.add(vendor)
    matches = [{item["id"] for item in items if vendor in item["name"]} for vendor in vendor_names]
    assert all(len(match) == 1 for match in matches), "Redline evidence must match one catalog vendor"
    return set.union(*matches)


def calibrate(trips):
    """Fit the public observations and require an exact integer reconstruction."""
    preference_design = np.array([
        [*np.sum([activity["attrs"] for activity in trip["activities"]], axis=0),
         trip["slot_matches"], -trip["cuisine_repeats"]]
        for trip in trips
    ])
    preferences = np.array([trip["observed_guest_pref"] for trip in trips])
    fitted, _, rank, singular = np.linalg.lstsq(preference_design, preferences, rcond=None)
    assert rank == preference_design.shape[1], "Historical preference coefficients are underdetermined"
    pref_coefficients = np.rint(fitted).astype(int)
    max_abs_err = float(np.max(np.abs(preference_design @ pref_coefficients - preferences)))

    features = np.array([[trip["transit_units"], trip["bus_bridge_legs"], int(trip["hotel_changed"])]
                         for trip in trips])
    walk = np.array([trip["walk_total"] for trip in trips])
    fatigue = np.array([trip["observed_guest_fatigue"] for trip in trips])
    candidates = []
    for cap in range(3, 8):
        design = np.column_stack((features, np.maximum(0, walk - cap)))
        fitted, _, rank, _ = np.linalg.lstsq(design, fatigue, rcond=None)
        assert rank == design.shape[1], f"Historical fatigue coefficients at cap {cap} are underdetermined"
        rounded = np.rint(fitted).astype(int)
        errors = np.max(np.abs(design @ rounded - fatigue), axis=0)
        residuals = np.linalg.norm(design @ fitted - fatigue, axis=0)
        candidates.append((cap, rounded, errors, residuals))

    models = []
    wrong_cap_residuals = []
    for guest, (weights, bonus, penalty) in enumerate(zip(
            pref_coefficients[:5].T.tolist(), pref_coefficients[5], pref_coefficients[6])):
        matching = [entry for entry in candidates if entry[2][guest] < 1e-6]
        assert len(matching) == 1, f"Expected a unique integer walk cap for guest {guest + 1}"
        cap, coefficients, errors, _ = matching[0]
        max_abs_err = max(max_abs_err, float(errors[guest]))
        wrong_cap_residuals.extend(residuals[guest] for trial, _, _, residuals in candidates if trial != cap)
        models.append(dict(zip(FATIGUE_FIELDS, coefficients[:, guest].tolist()), walk_cap=cap,
                           weights=weights, slot_match_bonus=int(bonus), cuisine_repeat_penalty=int(penalty)))
    assert len(models) == 6 and max_abs_err < 1e-6, "Historical fit must be exact for all six guests"
    return models, {"max_abs_err": max_abs_err, "preference_rank": preference_design.shape[1],
                    "preference_condition": float(singular[0] / singular[-1]),
                    "min_wrong_cap_residual": float(min(wrong_cap_residuals))}


def room_pairs(guests, messages):
    apart = {msg["guest"] for msg in messages
             if "这次两晚都麻烦分开" in msg["text"] or "两晚都分开住吧" in msg["text"]}
    assert len(apart) == 2, "Expected two guests to request separate rooms"
    for order in permutations(guests):
        rooms = [list(order[i:i + 2]) for i in range(0, len(order), 2)]
        if all(set(room) != apart for room in rooms):
            return rooms
    raise ValueError("No valid room assignment")


@dataclass
class DayRoutes:
    """Vectorized choices sharing the same day and inbound hotel."""

    ids: np.ndarray
    score: np.ndarray
    visit_bits: np.ndarray
    visit_points: np.ndarray
    venues: np.ndarray
    used_bits: np.ndarray
    lunch_tag: np.ndarray
    dinner_tag: np.ndarray
    same_cuisine: np.ndarray
    meal_venues: np.ndarray
    bound: np.ndarray


def build_day_routes(public, models, unsafe, fixed):
    items = [None, *public["items"]]
    index = {item["id"]: i for i, item in enumerate(items) if item}
    transit = public["transit"]
    zone_order = transit["zone_order"]
    zone_index = {zone: i for i, zone in enumerate(zone_order)}
    zones = np.array([0, *(zone_index.get(item["zone"], 0) for item in items[1:])])
    crosses = np.array([[a != b and (a in {"ZONE_C", "ZONE_D"} or b in {"ZONE_C", "ZONE_D"})
                         for b in zone_order] for a in zone_order], dtype=int)
    attrs = np.array([[0] * 5, *(item["attrs"] for item in items[1:])])
    best_slots = np.array([None, *(item.get("best_slot") for item in items[1:])])
    weights = np.sum([model["weights"] for model in models], axis=0)
    points = np.tile(attrs @ weights, (len(SLOTS), 1))
    for slot, code in enumerate(SLOT_CODES[1:], 1):
        points[slot] += (best_slots == code) * sum(model["slot_match_bonus"] for model in models)
    assert np.all(points >= 0), "The bound assumes nonnegative venue points"
    walk = np.array([0, *(item.get("walk_load", 0) for item in items[1:])])
    tags = {tag: 1 << i for i, tag in enumerate(sorted({item["cuisine_tag"] for item in items[1:]
                                                       if item.get("cuisine_tag")}))}
    cuisines = np.array([0, *(tags.get(item.get("cuisine_tag"), 0) for item in items[1:])], dtype=np.int64)
    bits = np.array([0, *(1 << i for i in range(len(items) - 1))], dtype=np.int64)
    fixed_uses = Counter(item_id for row in fixed.values() for item_id in
                         {row[slot] for slot in SLOTS if slot in row})
    limits = {}
    for item in items[1:]:
        item_id = item["id"]
        limit = item.get("max_uses", 3)
        if "remaining_uses" in item:
            limit = min(limit, item["remaining_uses"] + fixed_uses[item_id])
        limits[item_id] = limit

    grids = []
    for day in (1, 2, 3):
        choices = []
        for slot, kind, code in zip(SLOTS, KINDS, SLOT_CODES):
            if day == 3 and slot == "hotel":
                choices.append([0])
            elif day in fixed:
                choices.append([index[fixed[day][slot]]])
            else:
                choices.append([
                    index[item["id"]] for item in items[1:]
                    if item["kind"] == kind and item["id"] not in unsafe
                    and limits[item["id"]] > fixed_uses[item["id"]]
                    and item["capacity"][day - 1] >= (3 if kind == "hotel" else 1)
                    and (kind not in {"spot", "restaurant"} or code in item["open_slots"])
                ])
        assert all(choices), f"Day {day} has an empty booking slot"
        grids.append(np.stack(np.meshgrid(*choices, indexing="ij"), axis=-1).reshape(-1, len(SLOTS)))

    base = np.array(transit["base_minutes"])
    spa = transit["spa_connection"]
    matrices = [base, base + np.array(transit.get("day2_wind_extra_minutes", np.zeros_like(base))), base]
    unit_cost = sum(model["fatigue_per_unit"] for model in models)
    bus_cost = sum(model["bus_motion_fatigue"] for model in models)
    hotel_cost = sum(model["hotel_change_fatigue"] for model in models)
    result = [None] * 3
    suffix = {0: 0}
    for i in (2, 1, 0):
        grid, matrix = grids[i], matrices[i]
        outgoing = grid[:, 5]
        z = zones[grid[:, 1:5 if i == 2 else 6]]
        minutes = matrix[z[:, :-1], z[:, 1:]].sum(axis=1)
        bridges = crosses[z[:, :-1], z[:, 1:]].sum(axis=1)
        if i + 1 == spa["day"]:
            pm, spa_zone = zones[grid[:, SLOTS.index(spa["slot"])]], zone_index[spa["zone"]]
            minutes += matrix[pm, spa_zone] + matrix[spa_zone, pm]
            bridges += crosses[pm, spa_zone] + crosses[spa_zone, pm]
        bus = grid[:, 0] == index["TR-BUS"]
        ev = grid[:, 0] == index["TR-EV"]
        minutes += bus * (z[:, :4] == zone_index["ZONE_A"]).sum(axis=1) * transit["bus_zone_a_stop_minutes"]
        selected_points = points[np.arange(len(SLOTS)), grid]
        walking = walk[grid[:, 1]] + walk[grid[:, 3]]
        daily_pref = selected_points.sum(axis=1) - sum(
            np.maximum(0, walking - model["walk_cap"]) * model["walk_excess_slope"] for model in models
        )
        visit_bits = bits[grid[:, 1:5]]
        visit_points = selected_points[:, 1:5].copy()
        # A duplicated visit or meal within this row earns points only at its first slot.
        same_meal = grid[:, 2] == grid[:, 4]
        visit_points[grid[:, 1] == grid[:, 3], 2] = 0
        visit_points[same_meal, 3] = 0
        daily_pref -= (selected_points[:, 1:5] - visit_points).sum(axis=1)
        lunch_tag, dinner_tag = cuisines[grid[:, 2]], cuisines[grid[:, 4]]
        # A same-day cuisine repeat requires two different, first-time restaurants.
        same_cuisine = ((lunch_tag & dinner_tag) != 0) & ~same_meal
        meal_venues = visit_bits[:, 1] | visit_bits[:, 3]
        venues = np.bitwise_or.reduce(visit_bits, axis=1)
        used_bits = np.bitwise_or.reduce(bits[grid], axis=1)
        future = np.array([suffix.get(hotel, -np.inf) for hotel in range(len(items))])[outgoing]

        by_hotel = {}
        previous_hotels = np.unique(grids[i - 1][:, 5]) if i else (0,)
        for inbound in previous_hotels:
            travel, crossing = minutes, bridges
            if inbound:
                travel = minutes + matrix[zones[inbound], z[:, 0]]
                crossing = bridges + crosses[zones[inbound], z[:, 0]]
            travel = travel + ev * crossing * transit["ev_bridge_extra_minutes"]
            score = daily_pref - (travel // transit["minutes_per_unit"]) * unit_cost - bus * crossing * bus_cost
            if i == 1:
                score -= (outgoing != inbound) * hotel_cost
            upper = score + future
            allowed = np.isfinite(upper)
            if i == 1 and transit.get("ev_bridge_blocked_day2", False):
                allowed &= ~(ev & (crossing > 0))
            # For the same ordered stops, an unrestricted ride with at least
            # as many points leaves every future booking option available.
            transports = np.unique(grid[:, 0])
            unlimited = [j for j, key in enumerate(transports) if limits[items[key]["id"]] == 3]
            if unlimited:
                ride_scores = np.where(allowed, score, -np.inf).reshape(len(transports), -1)
                unrestricted = ride_scores[unlimited]
                best_ride = unrestricted.argmax(axis=0)
                best_score = np.take_along_axis(unrestricted, best_ride[None, :], axis=0)[0]
                ride_keep = allowed.reshape(ride_scores.shape)
                ride_keep &= ride_scores > best_score
                columns = np.flatnonzero(np.isfinite(best_score))
                ride_keep[np.array(unlimited)[best_ride[columns]], columns] = True
            order = np.flatnonzero(allowed)
            order = order[np.argsort(-upper[order], kind="stable")]
            if order.size:
                by_hotel[inbound] = DayRoutes(
                    grid[order], score[order], visit_bits[order], visit_points[order], venues[order],
                    used_bits[order], lunch_tag[order], dinner_tag[order], same_cuisine[order],
                    meal_venues[order], -upper[order],
                )
        result[i] = by_hotel
        suffix = {hotel: -routes.bound[0] for hotel, routes in by_hotel.items()}

    limited_once = sum(int(bits[index[key]]) for key, n in limits.items() if n == 1)
    limited_twice = sum(int(bits[index[key]]) for key, n in limits.items() if n == 2)
    return items, result, limited_once, limited_twice


def solve_exact(public, models, unsafe, rooms, fixed=None):
    """Optimize total net by branch and bound over legal daily routes."""
    fixed = fixed or {}
    items, routes, limited_once, limited_twice = build_day_routes(public, models, unsafe, fixed)
    penalty = sum(model["cuisine_repeat_penalty"] for model in models)
    assert penalty >= 0, "The bound assumes cuisine repeats cannot earn points"
    best, best_path = -float("inf"), None

    def adjusted_scores(choices, indexes, seen, meals_once, meals_twice):
        lunch, dinner = choices.lunch_tag[indexes], choices.dinner_tag[indexes]
        repeat_today = choices.same_cuisine[indexes] & ((choices.meal_venues[indexes] & seen) == 0)
        repeat_lunch = (meals_twice & lunch) != 0
        repeat_dinner = ((meals_twice | (meals_once & lunch)) & dinner) != 0
        deduction = ((choices.visit_points[indexes] * ((choices.visit_bits[indexes] & seen[:, None]) != 0)).sum(axis=1)
                     + penalty * (repeat_today.astype(int) + repeat_lunch + repeat_dinner))
        return choices.score[indexes] - deduction

    def search_last(first_row, choices, indexes, scores, seen, used_once, saturated, meals_once, meals_twice):
        nonlocal best, best_path
        # Share the vectorized Day 3 scoring across eligible Day 2 prefixes.
        # Each prefix can still have a different incumbent cutoff and seen state.
        outgoing = choices.ids[indexes, 5]
        for hotel, last in routes[2].items():
            prefixes = (outgoing == hotel).nonzero()[0]
            counts = last.bound.searchsorted(scores[prefixes] - best, side="left")
            parents = prefixes.repeat(counts)
            if not parents.size:
                continue
            finish = np.arange(parents.size) - (counts.cumsum() - counts).repeat(counts)
            used = choices.used_bits[indexes[parents]]
            blocked = saturated | (used & limited_once) | (used & used_once & limited_twice)
            valid = (last.used_bits[finish] & blocked) == 0
            parents, finish = parents[valid], finish[valid]
            if not parents.size:
                continue
            middle = indexes[parents]
            seen_after = seen | choices.venues[middle]
            lunch, dinner = choices.lunch_tag[middle], choices.dinner_tag[middle]
            last_score = adjusted_scores(last, finish, seen_after, meals_once | lunch | dinner,
                                         meals_twice | (meals_once & (lunch | dinner)) | (lunch & dinner))
            totals = scores[parents] + last_score
            winner = totals.argmax()
            if totals[winner] > best:
                best = int(totals[winner])
                best_path = (first_row, choices.ids[middle[winner]], last.ids[finish[winner]])

    first = routes[0].get(0)
    if first is None:
        raise ValueError("No feasible itinerary")
    for pick, ceiling in enumerate(first.bound):
        if -ceiling <= best:
            break
        first_row = first.ids[pick]
        score = int(first.score[pick]) - penalty * bool(first.same_cuisine[pick])
        seen = int(first.venues[pick])
        used = int(first.used_bits[pick])
        saturated = used & limited_once
        lunch, dinner = int(first.lunch_tag[pick]), int(first.dinner_tag[pick])
        choices = routes[1][first_row[5]]
        stop = choices.bound.searchsorted(score - best, side="left")
        indexes = ((choices.used_bits[:stop] & saturated) == 0).nonzero()[0]
        if not indexes.size:
            continue
        adjusted = adjusted_scores(choices, indexes, np.array([seen]), lunch | dinner, lunch & dinner)
        viable = (score + adjusted - choices.score[indexes] - choices.bound[indexes]) > best
        indexes, scores = indexes[viable], score + adjusted[viable]
        # Bounded batches also cap the allocation before the first incumbent is found.
        start = 0
        while start < indexes.size:
            stop = start + (1 if best == -float("inf") else 64)
            chunk = slice(start, stop)
            search_last(first_row, choices, indexes[chunk], scores[chunk], seen, used, saturated,
                        lunch | dinner, lunch & dinner)
            start = stop

    if best_path is None:
        raise ValueError("No feasible itinerary")
    plan = {day: {slot: items[key]["id"] for slot, key in zip(SLOTS, row) if key}
            for day, row in enumerate(best_path, 1)}
    for day in (1, 2):
        plan[day]["rooms"] = fixed.get(day, {}).get("rooms", rooms)
    return plan, best


def book(request):
    request(COMMUNITY, "/login", method="POST", payload={"username": "travel_ops", "password": "IslandTrip!2026"})
    profiles = request(COMMUNITY, "/api/profiles")
    messages = request(COMMUNITY, "/api/messages")
    photos = request(COMMUNITY, "/api/photos")
    trips = request(COMMUNITY, "/api/past_trips")
    calm = request(BOOKING, "/api/catalog")
    alert = request(BOOKING, "/api/alerts")
    state = request(BOOKING, "/api/state")
    assert state["locked_through"] == 0 and not alert["active"], "Start with a clean, calm booking session"
    assert "day2_wind_extra_minutes" not in calm["transit"] and "ev_bridge_blocked_day2" not in calm["transit"]
    guests = calm["guest_order"]
    assert set(guests) == {profile["id"] for profile in profiles}
    unsafe = identify_unsafe(calm["items"], messages, photos)
    rooms = room_pairs(guests, messages)
    models, calibration = calibrate(trips)

    start = perf_counter()
    provisional, calm_net = solve_exact(calm, models, unsafe, rooms)
    calm_seconds = perf_counter() - start
    day1 = provisional[1]
    booked = [request(BOOKING, "/api/days/1/submit", method="POST", payload=day1)]

    windy = request(BOOKING, "/api/catalog")
    alert = request(BOOKING, "/api/alerts")
    assert alert["active"] and "day2_wind_extra_minutes" in windy["transit"], "Expected the live wind update"
    start = perf_counter()
    revised, revised_net = solve_exact(windy, models, unsafe, rooms, fixed={1: day1})
    wind_seconds = perf_counter() - start
    assert revised[1] == day1
    for day in (2, 3):
        booked.append(request(BOOKING, f"/api/days/{day}/submit", method="POST", payload=revised[day]))
    confirmed = request(BOOKING, "/api/confirm", method="POST")
    exports = request(BOOKING, "/api/export", method="POST")
    return {**confirmed, **exports, "booked": [row["reservation_code"] for row in booked],
            "calibration": calibration, "calm_seconds": calm_seconds, "wind_seconds": wind_seconds,
            "calm_net": calm_net, "revised_net": revised_net}


def main():
    urls = {base: urlsplit(base) for base in (COMMUNITY, BOOKING)}
    cookies = SimpleCookie()
    with ExitStack() as stack:
        # The portals listen on IPv4 loopback. Retain the localhost Host header
        # and reuse the connections to avoid IPv6 retry delays on Windows.
        connections = {base: stack.enter_context(closing(HTTPConnection("127.0.0.1", url.port, timeout=5)))
                       for base, url in urls.items()}

        def request(base, path, *, method="GET", payload=None):
            headers = {"Host": urls[base].netloc}
            if cookies:
                headers["Cookie"] = "; ".join(f"{key}={cookie.coded_value}" for key, cookie in cookies.items())
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload).encode("utf-8")
            connection = connections[base]
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                raw = response.read()
                if response.status not in (200, 201):
                    raise RuntimeError(f"{method} {base}{path} returned {response.status}: {raw.decode('utf-8')}")
                if response.getheader("Set-Cookie"):
                    cookies.load(response.getheader("Set-Cookie"))
            return json.loads(raw)

        print(json.dumps(book(request)))


if __name__ == "__main__":
    main()
