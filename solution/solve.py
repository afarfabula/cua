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
    bay_max_heat: int
    bay_hotel: str
    switch_hotel: str
    day1_ride: str
    day2_max_heat: int
    day2_zone: str
    day2_ride: str


def read_rival_history(logs):
    """Use the matched replays in the seven historical weekend reports."""
    weekends = {entry["week"]: entry for entry in logs}
    assert len(logs) == len(weekends) == 7
    hot1, hotel1, bay1, ride1, hot2, zone2, ride2 = (weekends[f"WK-{i}"] for i in range(7, 0, -1))
    assert all(log["day1_rival_outcome"] == "COUNTER_SHIFT" for log in (hot1, hotel1, bay1, ride1))
    assert all(log["day1_rival_outcome"] == "CALM_SPLIT" and log["day2_rival_outcome"] == "DAY3_RIVAL_LOCK"
               for log in (hot2, zone2))
    assert ride2["day1_rival_outcome"] == "CALM_SPLIT" and ride2["day2_rival_outcome"] == "DAY3_CLEAR"

    hot, cap = re.search(r"热度为 (\d+) 时仍记录为 COUNTER_SHIFT，降为 (\d+) 时记录为 CALM_SPLIT",
                         hot1["impact_summary"]).groups()
    bay_cap = int(re.search(r"首日热度降为 (\d+) 时，首日记录为 CALM_SPLIT", bay1["impact_summary"])[1])
    switch_hotel = re.search(r"改住同区的 (HOTEL-[A-Z-]+) 时，首日记录为 CALM_SPLIT", hotel1["impact_summary"])[1]
    assert int(hot) == int(cap) + 1 and hot1["day1_heat"] >= int(hot)
    assert bay1["day1_heat"] == bay_cap + 1 and zone2["day1_heat"] == bay_cap
    assert hotel1["day1_hotel"] == bay1["day1_hotel"] == zone2["day1_hotel"] == ride2["day1_hotel"]
    assert bay1["day1_transport"] == zone2["day1_transport"] and bay1["day1_zones"] == zone2["day1_zones"]
    assert ride1["day1_heat"] <= int(cap)
    assert f"仅改乘 {hot1['day1_transport']} 时，首日记录为 CALM_SPLIT" in ride1["impact_summary"]

    hot, cool = re.search(r"次日热度从 (\d+) 降为 (\d+) 时，记录为 DAY3_CLEAR", hot2["impact_summary"]).groups()
    day2_max_heat = int(cool)
    assert int(hot) == hot2["day2_heat"] == day2_max_heat + 1
    assert zone2["day2_heat"] <= day2_max_heat and ride2["day2_heat"] <= day2_max_heat
    zone = re.search(r"次日午餐改回 (ZONE_[A-Z]) 时，记录为 DAY3_CLEAR", zone2["impact_summary"])[1]
    coastal, = set(zone2["day2_zones"]) - {zone}
    day2_ride = re.search(r"次日交通改为 (TR-[A-Z-]+) 时，记录为 DAY3_RIVAL_LOCK", ride2["impact_summary"])[1]
    return RivalLimits(int(cap), bay_cap, bay1["day1_hotel"], switch_hotel, ride1["day1_transport"],
                       day2_max_heat, coastal, day2_ride)


def keeps_rival_clear(day, row, items, limits):
    heat = sum(items[row[slot]]["popularity"] for slot in ACTIVITIES)
    if day == 1:
        cap = limits.bay_max_heat if row["hotel"] == limits.bay_hotel else limits.day1_max_heat
        return heat <= cap and row["transport"] != limits.day1_ride
    return (heat <= limits.day2_max_heat and row["transport"] != limits.day2_ride
            and all(items[row[slot]]["zone"] != limits.day2_zone for slot in SLOTS[1:]))


def items_by_id(catalog):
    return {item["id"]: item for item in catalog["items"]}


def best_local(items, unsafe, zone, day, slot, *, noise=None, cuisine=None):
    code = SLOT_CODES[slot]
    candidates = (item for item in items.values()
                  if item["id"] not in unsafe and item["zone"] == zone and item["capacity"][day - 1] > 0
                  and item.get("best_slot") == code and code in item["open_slots"]
                  and (noise is None or item["noise_level"] == noise)
                  and (cuisine is None or item.get("cuisine_tag") == cuisine))
    return min(candidates, key=lambda item: (item["popularity"], -sum(item["attrs"]), item["noise_level"]))["id"]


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


def probe(request, proposal, catalog, unsafe, limits, spa_spot, coastal_spot):
    # Share one quiet draft across both comparisons. The controls isolate a
    # same-zone hotel change and a pair of noisier, best-slot archived visits.
    items = items_by_id(catalog)
    assert items[limits.switch_hotel]["zone"] == items[limits.bay_hotel]["zone"]
    for day, slot, item_id in ((2, "pm_spot", spa_spot), (3, "am_spot", coastal_spot)):
        control, quiet = items[item_id], items[proposal[day][slot]]
        assert control["zone"] == quiet["zone"] and control["best_slot"] == quiet["best_slot"] == SLOT_CODES[slot]
        assert quiet["noise_level"] == 1 < control["noise_level"]
    drafts = (
        {**proposal, 1: {**proposal[1], "hotel": limits.switch_hotel}},
        {**proposal, 2: {**proposal[2], "pm_spot": spa_spot}, 3: {**proposal[3], "am_spot": coastal_spot}},
        proposal,
    )
    results = []
    for number, draft in enumerate(drafts, 1):
        assert not unsafe.intersection(row[slot] for row in draft.values() for slot in SLOTS if slot in row)
        assert all(keeps_rival_clear(day, draft[day], items, limits) for day in (1, 2))
        for day, row in draft.items():
            viable(catalog, day, row, (draft[earlier] for earlier in range(1, day)))
        result = request(COMMUNITY, "/api/poll", method="POST", payload={"days": draft})
        assert (result["polls_used"], result["polls_remaining"]) == (number, 4 - number)
        net = [pref - fatigue for pref, fatigue in zip(result["guest_pref"], result["guest_fatigue"], strict=True)]
        assert len(net) == len(catalog["guest_order"])
        assert sum(net) == result["total_net"] == result["group_wellness_net"] + result["group_coastal_net"]
        days = list(zip(result["day_pref"], result["day_fatigue"], result["day_net"], strict=True))
        assert len(days) == 3 and all(pref - fatigue == net for pref, fatigue, net in days)
        assert sum(result["day_pref"]) == sum(result["guest_pref"])
        assert sum(result["day_fatigue"]) == result["transit_fatigue_total"]
        assert sum(result["day_net"]) == result["total_net"]
        rank = (-result["overloaded_days"], result["total_net"],
                min(result["group_wellness_net"], result["group_coastal_net"]), min(net))
        results.append((rank, draft, result))
    _, plan, best = max(results, key=lambda entry: entry[0])
    return plan, best, results[-1][2]["coordination_fatigue_total"]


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
    assert len(trips) == 10 and len(photos) == 14
    guests = calm["guest_order"]
    assert set(guests) == {profile["id"] for profile in profiles}
    rooms = room_pairs(guests, messages)
    items = items_by_id(calm)
    unsafe = identify_unsafe(calm["items"], messages, photos)
    limits = read_rival_history(logs)

    # Use the archive's calm local loops as starting points. Keep the spa day
    # local and save the single accessible van permit for the coastal bridge.
    spa_zone = calm["transit"]["spa_connection"]["zone"]
    coast_zone = limits.day2_zone
    local = {}
    for trip in trips:
        if not trip["overloaded_days"] and len(set(trip["zone_sequence"])) == 1:
            local.setdefault(trip["zone_sequence"][0], trip)
    heritage_zone, = set(local) - {spa_zone, coast_zone}
    old_town, outing = local[heritage_zone], local[spa_zone]

    def choose(zone, day, slot, **preferences):
        return best_local(items, unsafe, zone, day, slot, **preferences)

    sequences = (
        (old_town["transport"], old_town["activities"][0]["id"],
         choose(heritage_zone, 1, "lunch", noise=1), choose(heritage_zone, 1, "pm_spot", noise=1),
         choose(heritage_zone, 1, "dinner"), limits.bay_hotel),
        (outing["transport"], *(activity["id"] for activity in outing["activities"][:2]),
         choose(spa_zone, 2, "pm_spot", noise=1), choose(spa_zone, 2, "dinner", noise=1), limits.bay_hotel),
        (limits.day2_ride, choose(coast_zone, 3, "am_spot", noise=1),
         choose(coast_zone, 3, "lunch", cuisine="home"), choose(coast_zone, 3, "pm_spot"),
         choose(coast_zone, 3, "dinner", cuisine="fish")),
    )
    proposal = {day: dict(zip(SLOTS, sequence)) for day, sequence in enumerate(sequences, 1)}
    for day in (1, 2):
        proposal[day]["rooms"] = rooms
        assert keeps_rival_clear(day, proposal[day], items, limits)
    spa_spot = choose(spa_zone, 2, "pm_spot", noise=2)
    coastal_spot = choose(coast_zone, 3, "am_spot", noise=2)
    plan, feedback, cost = probe(request, proposal, calm, unsafe, limits, spa_spot, coastal_spot)
    first, second, third = (plan[day] for day in (1, 2, 3))

    viable(calm, 1, first)
    reservation = request(BOOKING, "/api/days/1/submit", method="POST", payload=first)
    windy, split = refresh(request, 1, "calm_split", reservation)
    assert split["polls_used"] == 3 and split["rival_crowd_units"] == [0, 0, 0]
    assert items_by_id(windy)[limits.bay_hotel]["capacity"][1] == items[limits.bay_hotel]["capacity"][1]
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
