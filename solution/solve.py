"""Build and book an exact legal itinerary through the two public portals."""

import argparse
import json
import os
from http.cookiejar import CookieJar
from itertools import product
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener


PERSONAL_REDLINE = ("accessibility", "shellfish", "boat", "pork_alcohol", "nuts", None)
WELLNESS = (0, 3, 4)
COASTAL = (1, 2, 5)
SLOTS = ("transport", "am_spot", "lunch", "pm_spot", "dinner", "hotel")
DAY_CHOICES = ("spot", "restaurant", "spot", "restaurant")
DEFAULT_ROOMS = (("G1", "G2"), ("G3", "G4"), ("G5", "G6"))

# Findings transcribed from the frozen photos, the chat, and vendor descriptions.
PHOTO_FINDINGS = {
    "photo_01.png": "accessibility", "photo_02.png": "boat",
    "photo_03.png": "accessibility", "photo_04.png": "shellfish",
    "photo_05.png": "nuts", "photo_06.png": "accessibility",
    "photo_07.png": None, "photo_08.png": None,
}
TEXT_FINDINGS = {"TR-FERRY": ("boat",), "TR-MINIVAN": ("accessibility",),
                 "REST-WINEPORK": ("pork_alcohol",)}
CHAT_REQUIREMENTS = {
    "G1": ("全程坐轮椅", "没有轮椅坡道"),
    "G2": ("虾、蟹、贝类", "海鱼我可以吃"),
    "G3": ("渡轮、快艇都别安排",),
    "G4": ("猪肉和烹调用的酒都要避开", "这次两晚都麻烦分开"),
    "G5": ("花生和其他坚果严重过敏",),
    "G6": ("赵敏和我两晚都分开住",),
}


def _route(public, wind_alert):
    rules = public["transit"]
    zones = {zone: i for i, zone in enumerate(rules["zone_order"])}
    unit = rules["minutes_per_unit"]
    base = [[minutes // unit for minutes in row] for row in rules["base_minutes"]]
    windy = [[a + b // unit for a, b in zip(row, increments)]
             for row, increments in zip(base, rules["day2_wind_extra_minutes"])] if wind_alert else base
    return zones, (base, windy if wind_alert else base, base), zones[rules["spa_connection"]["zone"]]


def evaluate_plan(public, redlines, plan, wind_alert):
    """Reference Python replay, including partial and redline-violating plans."""
    rules = public["transit"]
    items = {item["id"]: item for item in public["items"]}
    guests = public["guest_order"]
    zones, matrices, spa = _route(public, wind_alert)
    access = boat = dietary = units = 0
    rooms_ok = open_ok = True
    pref = [0] * 6
    seen = set()
    previous_hotel = None
    for day, matrix in enumerate(matrices, 1):
        selection = plan.get(day, {})
        hotel = selection.get("hotel")
        rooms = selection.get("rooms") or ()
        conflict = any(set(room) == {"G4", "G6"} for room in rooms)
        if day < 3:
            rooms_ok &= bool(hotel and "accessibility" not in redlines.get(hotel, ())
                             and not conflict and len(rooms) == 3
                             and all(len(room) == 2 for room in rooms)
                             and sorted(guest for room in rooms for guest in room if guest) == sorted(guests))
        previous_zone = zones[items[previous_hotel]["zone"]] if previous_hotel else None
        for slot in SLOTS if day < 3 else SLOTS[:-1]:
            item_id = selection.get(slot)
            if not item_id:
                open_ok = False
                continue
            item = items[item_id]
            flags = redlines.get(item_id, ())
            access += "accessibility" in flags
            boat += "boat" in flags
            dietary += sum(flag in flags for flag in ("shellfish", "pork_alcohol", "nuts"))
            open_ok &= item["capacity"][day - 1] >= (3 if slot == "hotel" else 1)
            if item_id not in seen:
                for g, points in enumerate(item["preferences"]):
                    if PERSONAL_REDLINE[g] not in flags and not (slot == "hotel" and conflict
                                                                 and g in (3, 5)):
                        pref[g] += points
                if item["kind"] in DAY_CHOICES:
                    seen.add(item_id)
            if slot != "transport":
                zone = zones[item["zone"]]
                if previous_zone is not None:
                    units += matrix[previous_zone][zone]
                if day == 2 and slot == "pm_spot" and zone != spa:
                    units += matrix[zone][spa] + matrix[spa][zone]
                previous_zone = zone
        previous_hotel = hotel
    changed_hotels = all(plan.get(day, {}).get("hotel") for day in (1, 2)) and (
        plan[1]["hotel"] != plan[2]["hotel"])
    fatigue = [units * weight + (move if changed_hotels else 0)
               for weight, move in zip(rules["guest_fatigue_per_unit"], rules["hotel_change_fatigue"])]
    net = [points - cost for points, cost in zip(pref, fatigue)]
    return {"accessibility_violations": access, "boat_violations": boat,
            "dietary_violations": dietary, "rooming_ok": rooms_ok, "open_schedule_ok": open_ok,
            "transit_fatigue_total": sum(fatigue), "guest_fatigue": fatigue, "guest_pref": pref,
            "guest_net": net, "group_wellness_net": sum(net[g] for g in WELLNESS),
            "group_coastal_net": sum(net[g] for g in COASTAL), "total_net": sum(net)}


def _distinct_bound(items):
    """For each used-mask, bound new points by taking the best unseen items."""
    ranked = sorted(enumerate(items), key=lambda pair: -sum(pair[1]["preferences"]))
    scores = [(1 << i, sum(item["preferences"])) for i, item in ranked]
    bounds = []
    for mask in range(1 << len(items)):
        row = [0]
        for bit, score in scores:
            if score > 0 and not mask & bit:
                row.append(row[-1] + score)
        bounds.append((row + [row[-1]] * 6)[:7])
    return bounds


def solve_optimal(public, redlines, *, wind_alert=False, locked=None):
    """Return a maximum-total legal plan and its metrics, without external solvers.

    Search the 12 visit/meal choices and both hotel nights. The suffix bounds
    relax, respectively, repeat discounts and visit order. Pruning is exact
    because either relaxation can only overestimate the best remaining net.
    """
    locked = locked or {}
    rules = public["transit"]
    zones, matrices, spa = _route(public, wind_alert)
    fatigue_weight = sum(rules["guest_fatigue_per_unit"])
    move_cost = sum(rules["hotel_change_fatigue"])
    legal = [item for item in public["items"] if not redlines.get(item["id"])]

    def available(kind, day, slot):
        fixed = locked.get(day, {}).get(slot)
        choices = [item for item in legal if item["kind"] == kind
                   and item["capacity"][day - 1] >= (3 if kind == "hotel" else 1)
                   and (fixed is None or item["id"] == fixed)]
        if not choices:
            raise ValueError(f"No legal choice for Day {day} {slot}")
        return choices

    rides = [max(available("transport", day, "transport"), key=lambda item: sum(item["preferences"]))
             for day in (1, 2, 3)]
    spots = [item for item in legal if item["kind"] == "spot"]
    meals = [item for item in legal if item["kind"] == "restaurant"]
    meal_shift = len(spots)
    spot_mask = (1 << meal_shift) - 1
    bits = {item["id"]: 1 << i for i, item in enumerate(spots + meals)}
    spot_bound, meal_bound = _distinct_bound(spots), _distinct_bound(meals)
    slots = [(day, slot, kind) for day in (1, 2, 3)
             for slot, kind in zip(SLOTS[1:], DAY_CHOICES + ("hotel",))
             if day < 3 or slot != "hotel"]
    candidates = [available(kind, day, slot) for day, slot, kind in slots]
    end = len(slots)
    remaining = [(0, 0)] * (end + 1)
    for i in range(end - 1, -1, -1):
        ns, nr = remaining[i + 1]
        remaining[i] = ns + (slots[i][2] == "spot"), nr + (slots[i][2] == "restaurant")

    best, best_path = None, None
    path = [None] * end
    ride_points = sum(sum(item["preferences"]) for item in rides)
    hotel_slots = [i for i, (_, _, kind) in enumerate(slots) if kind == "hotel"]
    hotel_pairs = product(*(candidates[i] for i in hotel_slots))
    for night1, night2 in sorted(hotel_pairs, key=lambda pair: (
            -sum(sum(item["preferences"]) for item in pair) + move_cost * (pair[0] != pair[1]))):
        hotel_candidates = {hotel_slots[0]: [night1], hotel_slots[1]: [night2]}
        hotel_points = sum(night1["preferences"]) + sum(night2["preferences"])
        starting_score = ride_points + hotel_points - move_cost * (night1 != night2)
        relaxed = [[0] * 5 for _ in range(end + 1)]
        min_cost = [[0] * 5 for _ in range(end + 1)]
        moves = [[] for _ in slots]

        for i in range(end - 1, -1, -1):
            day, slot, _ = slots[i]
            matrix = matrices[day - 1]
            for prev in range(5):  # 4 marks the start without an inbound leg.
                options = []
                for item in hotel_candidates.get(i, candidates[i]):
                    item_id = item["id"]
                    zone = zones[item["zone"]]
                    bit = bits.get(item_id, 0)
                    points = sum(item["preferences"]) if bit else 0
                    units = matrix[prev][zone] if prev < 4 else 0
                    if day == 2 and slot == "pm_spot" and zone != spa:
                        units += matrix[zone][spa] + matrix[spa][zone]
                    options.append((item_id, zone, bit, points, units * fatigue_weight))
                suffix = relaxed[i + 1]

                def upper(option):
                    _, zone, _, points, cost = option
                    return max(points, 0) - cost + suffix[zone]

                options.sort(key=upper, reverse=True)
                moves[i].append(options)
                relaxed[i][prev] = upper(options[0])
                min_cost[i][prev] = min(cost + min_cost[i + 1][zone]
                                        for _, zone, _, _, cost in options)

        prefix_best = {}

        def search(i, prev, used, score):
            nonlocal best, best_path
            if best is not None and score + relaxed[i][prev] <= best:
                return
            if i == end:
                best, best_path = score, path.copy()
                return
            ns, nr = remaining[i]
            unique_points = spot_bound[used & spot_mask][ns] + meal_bound[used >> meal_shift][nr]
            if best is not None and score + unique_points - min_cost[i][prev] <= best:
                return
            state = (i, prev, used)
            if prefix_best.get(state, score - 1) >= score:
                return
            prefix_best[state] = score
            for item_id, zone, bit, points, cost in moves[i][prev]:
                path[i] = item_id
                search(i + 1, zone, used | bit, score - cost + (0 if used & bit else points))

        search(0, 4, 0, starting_score)

    if best_path is None:
        raise ValueError("No legal itinerary")
    plan = {day: {"transport": ride["id"]} for day, ride in enumerate(rides, 1)}
    for (day, slot, _), item_id in zip(slots, best_path):
        plan[day][slot] = item_id
    for day in (1, 2):
        plan[day]["rooms"] = locked.get(day, {}).get("rooms") or [list(room) for room in DEFAULT_ROOMS]
    metrics = evaluate_plan(public, redlines, plan, wind_alert)
    if metrics["total_net"] != best:
        raise RuntimeError("Exact search and Python replay disagree")
    return {"plan": plan, "metrics": metrics}


class Portal:
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def read(self, base, path, *, method="GET", payload=None):
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(base.rstrip("/") + path, data=body, method=method,
                          headers={"Content-Type": "application/json"} if body is not None else {})
        with self.opener.open(request, timeout=15) as response:
            return response.read()

    def json(self, base, path, **kwargs):
        return json.loads(self.read(base, path, **kwargs))


def read_community(portal, base):
    profiles = portal.json(base, "/api/profiles")
    messages = portal.json(base, "/api/messages")
    photos = portal.json(base, "/api/photos")
    by_id = {message["id"]: message for message in messages}
    if [profile["id"] for profile in profiles] != [f"G{i}" for i in range(1, 7)]:
        raise RuntimeError("The booking party differs from the six group members")
    for guest, requirements in CHAT_REQUIREMENTS.items():
        notes = " ".join(message["text"] for message in messages if message["guest"] == guest)
        if any(requirement not in notes for requirement in requirements):
            raise RuntimeError(f"Recheck updated trip requirements for {guest}")
    if {photo["name"] for photo in photos} != PHOTO_FINDINGS.keys():
        raise RuntimeError("The group album differs from the reviewed sources")
    findings = dict(TEXT_FINDINGS)
    for photo in photos:
        message = by_id[photo["message_id"]]
        if (message.get("photo"), message.get("item_id")) != (photo["name"], photo["item_id"]):
            raise RuntimeError("Photo and chat attachment differ")
        if not portal.read(base, photo["url"]).startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("A reviewed photo is missing or invalid")
        flag = PHOTO_FINDINGS[photo["name"]]
        if flag:
            findings[photo["item_id"]] = (flag,)
    return findings


def book_trip(community, booking, password):
    portal = Portal()
    credentials = {"username": "travel_ops", "password": password}
    portal.json(community, "/login", method="POST", payload=credentials)
    findings = read_community(portal, community)
    portal.json(booking, "/login", method="POST", payload=credentials)
    state = portal.json(booking, "/api/state")
    if state["protected_booking"] != {"booking_id": "BOOK-SPA-01", "status": "confirmed",
                                      "day": 2, "slot": "PM", "zone": "ZONE_B", "party_size": 2}:
        raise RuntimeError("Protected spa booking differs from the confirmed reservation")
    locked = {row["day"]: {key: value for key, value in row.items() if key in (*SLOTS, "rooms")}
              for row in state["days"]}
    reservations = {row["day"]: row["reservation_code"] for row in state["days"]}
    for day in range(state["locked_through"] + 1, 4):
        alerts = portal.json(booking, "/api/alerts")
        public = portal.json(booking, "/api/catalog")
        if day > 1 and (not alerts["active"] or alerts["alerts"] != public["alerts"]):
            raise RuntimeError("Expected the latest wind notice and live availability after Day 1")
        result = solve_optimal(public, findings, wind_alert=alerts["active"], locked=locked)
        locked[day] = result["plan"][day]
        receipt = portal.json(booking, f"/api/days/{day}/submit", method="POST", payload=locked[day])
        reservations[day] = receipt["reservation_code"]
    confirmation = portal.json(booking, "/api/confirm", method="POST")
    export = portal.json(booking, "/api/export", method="POST")
    return {"reservations": reservations, **confirmation, **export}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--community", default=os.environ.get("TRAVEL_COMMUNITY_URL", "http://localhost:8081"))
    parser.add_argument("--booking", default=os.environ.get("TRAVEL_BOOKING_URL", "http://localhost:8082"))
    args = parser.parse_args()
    print(json.dumps(book_trip(args.community, args.booking,
                              os.environ.get("TRAVEL_PORTAL_PASSWORD", "IslandTrip!2026")),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
