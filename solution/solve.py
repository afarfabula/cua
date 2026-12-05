"""Play the three booking stages using public history and draft feedback."""

import json
import re
from collections import Counter
from contextlib import ExitStack, closing
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from itertools import permutations
from time import perf_counter
from urllib.parse import urlsplit

COMMUNITY = "http://localhost:8081"
BOOKING = "http://localhost:8082"
SLOTS = ("transport", "am_spot", "lunch", "pm_spot", "dinner", "hotel")
SLOT_CODES = dict(zip(SLOTS, (None, "AM", "LUNCH", "PM", "DINNER", None)))
LOGIN = {"username": "travel_ops", "password": "IslandTrip!2026"}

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


def read_rival_history(logs):
    """Extract the isolated collisions and negative controls from the five weekends."""
    weekends = {entry["weekend_id"]: entry for entry in logs}
    assert set(weekends) == {f"WK-{i}" for i in range(1, 6)} and len(logs) == 5
    observations = (("WK-5", r"打卡 (SPOT-[A-Z-]+)"),
                    ("WK-4", r"晚餐订了 (REST-[A-Z-]+)"),
                    ("WK-3", r"却用了 (TR-[A-Z-]+)"))
    day1 = set()
    for weekend, pattern in observations:
        log = weekends[weekend]
        assert log["day1_reaction"] == "COUNTER_SHIFT"
        day1.add(re.search(pattern, log["day1_peer"])[1])
    coastal, van = re.search(r"落在 (ZONE_[A-Z])，或单独占用 (TR-[A-Z-]+)",
                             weekends["WK-2"]["day2_peer"]).groups()
    assert weekends["WK-2"]["day1_reaction"] == weekends["WK-1"]["day1_reaction"] == "CALM_SPLIT"
    assert weekends["WK-2"]["day2_reaction"] == "DAY3_RIVAL_LOCK"
    clear = weekends["WK-1"]
    assert clear["day2_reaction"] == "DAY3_CLEAR"
    return day1, coastal, van, clear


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


def probe(request, proposal, unsafe):
    # Single-slot controls preserve the zones, hotels, and rides while testing two pairings.
    controls = ((2, "pm_spot", "SPOT-SPRING-PAVILION"), (3, "am_spot", "SPOT-SALT-MUSEUM"))
    drafts = [{**proposal, day: {**proposal[day], slot: alternate}} for day, slot, alternate in controls]
    drafts.append(proposal)
    results = []
    for number, draft in enumerate(drafts, 1):
        assert not unsafe.intersection(row[slot] for row in draft.values() for slot in SLOTS if slot in row)
        result = request(COMMUNITY, "/api/poll", method="POST", payload={"days": draft})
        assert (result["polls_used"], result["polls_remaining"]) == (number, 4 - number)
        assert result["rooming_ok"]
        assert all(result[key] == 0 for key in ("accessibility_violations", "boat_violations", "dietary_violations"))
        results.append((draft, result))
    plan, best = max(results, key=lambda entry: entry[1]["total_net"])
    assert (best["synergy_hits"], best["clash_hits"], best["fatigue_cliff_days"]) == (4, 0, 0)
    assert all(best["synergy_hits"] > result["synergy_hits"] and best["total_net"] > result["total_net"]
               for _, result in results if result is not best)
    return plan, best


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
    first_collisions, coastal_zone, rival_van, clear = read_rival_history(logs)

    # Reuse the archive's local Day 2 outing near the spa. The calm split and
    # clear coastal release in rival history support the two other drafts.
    outing = next(trip for trip in trips if trip["activities"][0]["id"] == "SPOT-CRAFT" and trip["synergy_hits"])
    sequences = (("TR-EV", "SPOT-SCHOOL", "REST-NOODLE", "SPOT-HISTORY", "REST-COURTYARD", "HOTEL-BAY"),
                 ("TR-EV", *(activity["id"] for activity in outing["activities"])),
                 (rival_van, "SPOT-BOARDWALK", "REST-RICE", "SPOT-TIDE", "REST-FISH"))
    proposal = {day: dict(zip(SLOTS, sequence)) for day, sequence in enumerate(sequences, 1)}
    for day in (1, 2):
        proposal[day]["rooms"] = rooms
    plan, feedback = probe(request, proposal, unsafe)
    first, second, third = (plan[day] for day in (1, 2, 3))
    assert first_collisions.isdisjoint(first[slot] for slot in SLOTS)
    assert second["transport"] != rival_van and all(items[second[s]]["zone"] != coastal_zone for s in SLOTS[1:])

    viable(calm, 1, first)
    reservation = request(BOOKING, "/api/days/1/submit", method="POST", payload=first)
    windy, split = refresh(request, 1, "calm_split", reservation)
    assert split["polls_used"] == feedback["polls_used"]
    assert items_by_id(windy)["HOTEL-BAY"]["capacity"][1] == clear["hotel_bay_night2_rooms"]
    check_wind_route(windy, first, second)
    viable(windy, 2, second, (first,))
    reservation = request(BOOKING, "/api/days/2/submit", method="POST", payload=second)
    live, cleared = refresh(request, 2, "day3_clear", reservation)
    assert cleared["polls_used"] == feedback["polls_used"]
    assert cleared["rival_crowd_units"] == clear["crowd_delay_minutes"] == [0, 0, 0]
    assert items_by_id(live)["REST-FISH"]["capacity"][2] == clear["rest_fish_day3_groups"]
    viable(live, 3, third, (first, second))
    request(BOOKING, "/api/days/3/submit", method="POST", payload=third)
    confirmed = request(BOOKING, "/api/confirm", method="POST")
    assert confirmed["confirmed"]
    request(BOOKING, "/api/export", method="POST")

    # The live Day 2 legs have zero wind delay and the rival added no crowd.
    # The draft's reported coordination cost is the only adjustment.
    cost = feedback["coordination_fatigue_total"]
    return {"polls_used": cleared["polls_used"], "rival_mode": cleared["rival_mode"],
            "total_net": feedback["total_net"] - cost,
            "transit_fatigue_total": feedback["transit_fatigue_total"] + cost,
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
