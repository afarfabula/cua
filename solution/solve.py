"""Play the three booking stages using public history and draft feedback."""

import json
import re
from collections import Counter
from contextlib import ExitStack, closing
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from itertools import permutations
from time import perf_counter
from typing import NamedTuple
from urllib.parse import urlsplit

COMMUNITY = "http://localhost:8081"
BOOKING = "http://localhost:8082"
SLOTS = ("transport", "am_spot", "lunch", "pm_spot", "dinner", "hotel")
SLOT_CODES = dict(zip(SLOTS, (None, "AM", "LUNCH", "PM", "DINNER", None)))
ACTIVITIES = SLOTS[1:5]
LOGIN = {"username": "travel_ops", "password": "IslandTrip!2026"}
POLL_FIELDS = {
    "polls_used", "polls_remaining", "guest_pref", "guest_fatigue", "guest_net",
    "group_wellness_net", "group_coastal_net", "total_net", "transit_fatigue_total",
    "accessibility_violations", "boat_violations", "dietary_violations", "rooming_ok",
    "coordination_fatigue_per_guest", "coordination_fatigue_total", "overloaded_days", "summary",
}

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


def room_pairs(guests, messages):
    apart = {msg["guest"] for msg in messages
             if "这次两晚都麻烦分开" in msg["text"] or "两晚都分开住吧" in msg["text"]}
    assert len(apart) == 2, "Expected two guests to request separate rooms"
    for order in permutations(guests):
        rooms = [list(order[i:i + 2]) for i in range(0, len(order), 2)]
        if all(set(room) != apart for room in rooms):
            return rooms
    raise ValueError("No valid room assignment")


class RivalLimits(NamedTuple):
    day1_max_heat: int
    day1_hotel: str
    day1_ride: str
    day2_max_heat: int
    day2_zone: str
    day2_ride: str
    calm_hotel: str


def read_rival_history(logs):
    """Read the heat boundaries and the matched hotel, zone and ride controls."""
    weekends = {entry["week"]: entry for entry in logs}
    assert len(logs) == len(weekends) == 6
    hot1, hotel1, ride1, hot2, zone2, ride2 = (weekends[f"WK-{i}"] for i in range(6, 0, -1))
    assert all(log["day1_rival_outcome"] == "COUNTER_SHIFT" for log in (hot1, hotel1, ride1))
    assert all(log["day1_rival_outcome"] == "CALM_SPLIT" and log["day2_rival_outcome"] == "DAY3_RIVAL_LOCK"
               for log in (hot2, zone2, ride2))
    assert all(hot1[key] == hot2[key] for key in ("day1_hotel", "day1_transport", "day1_zones"))
    assert hot1["day1_heat"] == hot2["day1_heat"] + 1
    assert hotel1["day1_heat"] < hot2["day1_heat"] and hotel1["day1_transport"] == hot2["day1_transport"]
    assert ride1["day1_heat"] < hot2["day1_heat"] and ride1["day1_hotel"] == hot2["day1_hotel"]
    clear = re.search(r"次日热度降至 (\d+) 时记录为 DAY3_CLEAR", hot2["impact_summary"])
    assert clear
    day2_max_heat = int(clear[1])
    assert hot2["day2_heat"] == day2_max_heat + 1
    assert zone2["day2_heat"] == ride2["day2_heat"] == day2_max_heat
    assert "DAY3_CLEAR" in zone2["impact_summary"] and "DAY3_CLEAR" in ride2["impact_summary"]
    coastal, = set(zone2["day2_zones"]) - set(hot2["day2_zones"])
    assert ride2["day2_zones"] == hot2["day2_zones"] and ride2["day2_transport"] != hot2["day2_transport"]
    return RivalLimits(hot2["day1_heat"], hotel1["day1_hotel"], ride1["day1_transport"],
                       day2_max_heat, coastal, ride2["day2_transport"], hot2["day1_hotel"])


def keeps_rival_clear(day, row, items, limits):
    heat = sum(items[row[slot]]["popularity"] for slot in ACTIVITIES)
    if day == 1:
        return (heat <= limits.day1_max_heat and row["hotel"] != limits.day1_hotel
                and row["transport"] != limits.day1_ride)
    return (heat <= limits.day2_max_heat and row["transport"] != limits.day2_ride
            and all(items[row[slot]]["zone"] != limits.day2_zone for slot in SLOTS[1:]))


def items_by_id(catalog):
    return {item["id"]: item for item in catalog["items"]}


def viable(catalog, day, selection, booked=()):
    items = items_by_id(catalog)
    uses = Counter(key for earlier in booked for key in {earlier[s] for s in SLOTS if s in earlier})
    for slot in SLOTS:
        if slot not in selection:
            continue
        item = items[selection[slot]]
        assert item["capacity"][day - 1] >= (3 if slot == "hotel" else 1), item["id"]
        assert uses[item["id"]] < item.get("max_uses", 3), item["id"]
        if SLOT_CODES[slot]:
            assert SLOT_CODES[slot] in item["open_slots"], item["id"]


def check_wind_route(catalog, first, second):
    items = items_by_id(catalog)
    transit = catalog["transit"]
    spa = transit["spa_connection"]
    assert spa["day"] == 2 and spa["round_trip"] and transit["ev_bridge_blocked_day2"]
    zones = [items[first["hotel"]]["zone"], *(items[second[slot]]["zone"] for slot in SLOTS[1:])]
    legs = [*zip(zones, zones[1:]), (items[second[spa["slot"]]]["zone"], spa["zone"])]
    assert all(a == b for a, b in legs), "The calm draft must still use the same local route under wind"
    index = transit["zone_order"].index(spa["zone"])
    assert transit["day2_wind_extra_minutes"][index][index] == 0


def refresh(request, locked, mode, reservation):
    catalog = request(BOOKING, "/api/catalog")
    alerts = request(BOOKING, "/api/alerts")
    state = request(BOOKING, "/api/state")
    assert state["locked_through"] == locked and state["rival_mode"] == catalog["rival_mode"] == mode
    assert alerts["active"] and alerts["alerts"] == state["alerts"] == catalog["alerts"] == reservation["alerts"]
    assert any(alert["id"] == f"ALERT-RIVAL-0{locked}" for alert in alerts["alerts"])
    assert state["days"][-1]["reservation_code"] == reservation["reservation_code"]
    return catalog, state


def probe(request, proposal, catalog, unsafe, limits):
    # The quiet draft is the shared A in two single-slot comparisons. Choose the
    # highest-star louder B in the same zone that preserves the rival split.
    items = items_by_id(catalog)
    drafts = []
    for day, slot in ((1, "lunch"), (2, "pm_spot")):
        row = proposal[day]
        quiet = items[row[slot]]
        alternatives = (item for item in items.values()
                        if item["kind"] == quiet["kind"] and item["zone"] == quiet["zone"]
                        and item["noise_level"] > quiet["noise_level"] and item["stars"] > quiet["stars"]
                        and item["id"] not in unsafe
                        and item["capacity"][day - 1] > 0 and SLOT_CODES[slot] in item["open_slots"]
                        and keeps_rival_clear(day, {**row, slot: item["id"]}, items, limits))
        louder = max(alternatives, key=lambda item: item["stars"])
        drafts.append({**proposal, day: {**row, slot: louder["id"]}})
    drafts.append(proposal)
    results = []
    for number, draft in enumerate(drafts, 1):
        assert not unsafe.intersection(row[slot] for row in draft.values() for slot in SLOTS if slot in row)
        for day, row in draft.items():
            viable(catalog, day, row, (draft[earlier] for earlier in range(1, day)))
        result = request(COMMUNITY, "/api/poll", method="POST", payload={"days": draft})
        assert set(result) == POLL_FIELDS
        assert (result["polls_used"], result["polls_remaining"]) == (number, 4 - number)
        assert result["rooming_ok"] and result["overloaded_days"] == 0
        assert all(result[key] == 0 for key in ("accessibility_violations", "boat_violations", "dietary_violations"))
        net = [pref - fatigue for pref, fatigue in zip(result["guest_pref"], result["guest_fatigue"], strict=True)]
        assert len(net) == len(catalog["guest_order"])
        assert sum(net) == result["total_net"] == result["group_wellness_net"] + result["group_coastal_net"]
        results.append((draft, result))
    plan, best = max(results, key=lambda entry: (entry[1]["total_net"],
                                                 min(entry[1]["group_wellness_net"], entry[1]["group_coastal_net"])))
    return plan, best, results[-1][1]["coordination_fatigue_total"]


def book(request):
    for base in (COMMUNITY, BOOKING):
        request(base, "/login", method="POST", payload=LOGIN)
    profiles = request(COMMUNITY, "/api/profiles")
    messages = request(COMMUNITY, "/api/messages")
    photos = request(COMMUNITY, "/api/photos")
    trips = request(COMMUNITY, "/api/past_trips")
    poll_status = request(COMMUNITY, "/api/poll/status")
    calm = request(BOOKING, "/api/catalog")
    logs = request(BOOKING, "/api/rival_logs")
    alerts = request(BOOKING, "/api/alerts")
    state = request(BOOKING, "/api/state")
    assert not alerts["active"] and state["locked_through"] == 0 and state["rival_mode"] == "pending"
    assert poll_status == {"polls_used": 0, "polls_remaining": 4} and state["polls_used"] == 0
    assert len(trips) == 6 and len(photos) == 14
    guests = calm["guest_order"]
    assert set(guests) == {profile["id"] for profile in profiles}
    rooms = room_pairs(guests, messages)
    items = items_by_id(calm)
    unsafe = identify_unsafe(calm["items"], messages, photos)
    limits = read_rival_history(logs)

    # Start with archived heritage and spa-zone outings. Pair quiet activities
    # and meals, keep Day 2 local, and save the accessible van for the coast.
    spa = calm["transit"]["spa_connection"]
    outing = next(trip for trip in trips if set(trip["zone_sequence"]) == {spa["zone"]}
                  and trip["overloaded_days"] == 0 and len(trip["activities"]) == 5)
    old_town = next(trip for trip in trips if trip["activities"][0]["id"] == "SPOT-SCHOOL")
    sequences = ((old_town["transport"], old_town["activities"][0]["id"],
                  "REST-COURTYARD", "SPOT-BAMBOO-STUDY", "REST-OLDMILL", limits.calm_hotel),
                 (outing["transport"], *(activity["id"] for activity in outing["activities"][:2]),
                  "SPOT-MOSS-COURTYARD", "REST-BROTH-HOUSE", outing["activities"][-1]["id"]),
                 (limits.day2_ride, "SPOT-PINE-COVE", "REST-RICE", "SPOT-TIDE", "REST-FISH"))
    proposal = {day: dict(zip(SLOTS, sequence)) for day, sequence in enumerate(sequences, 1)}
    for day in (1, 2):
        proposal[day]["rooms"] = rooms
        assert keeps_rival_clear(day, proposal[day], items, limits)
    plan, feedback, cost = probe(request, proposal, calm, unsafe, limits)
    first, second, third = (plan[day] for day in (1, 2, 3))

    viable(calm, 1, first)
    reservation = request(BOOKING, "/api/days/1/submit", method="POST", payload=first)
    windy, split = refresh(request, 1, "calm_split", reservation)
    assert split["polls_used"] == 3
    check_wind_route(windy, first, second)
    viable(windy, 2, second, (first,))
    reservation = request(BOOKING, "/api/days/2/submit", method="POST", payload=second)
    live, cleared = refresh(request, 2, "day3_clear", reservation)
    assert cleared["polls_used"] == split["polls_used"]
    assert cleared["rival_crowd_units"] == [0, 0, 0]
    viable(live, 3, third, (first, second))
    request(BOOKING, "/api/days/3/submit", method="POST", payload=third)
    confirmed = request(BOOKING, "/api/confirm", method="POST")
    assert confirmed["confirmed"]
    request(BOOKING, "/api/export", method="POST")

    # The live Day 2 legs have zero wind delay and the rival added no crowd.
    # The draft's reported coordination cost is the only adjustment.
    return {"polls_used": cleared["polls_used"], "rival_mode": cleared["rival_mode"],
            "total_net": feedback["total_net"] - cost,
            "transit_fatigue_total": sum(feedback["guest_fatigue"]) + cost,
            "confirmed": confirmed["confirmed"]}


def main():
    start = perf_counter()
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

        summary = book(request)
    summary["elapsed_seconds"] = round(perf_counter() - start, 4)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
