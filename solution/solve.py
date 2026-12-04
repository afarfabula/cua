"""Calibrate the operating records, optimize each room type, and publish."""

import io
import json
import os
from functools import partial
from itertools import product
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image

from planner import Planner


ROOMS = ("DLX", "STE", "FAM")
ROUNDS = ("T-14", "T-5", "T-1")
NIGHTS = ("D1", "D2", "D3", "D4", "D5")
SLOPES = range(10, 61, 5)
HISTORY_TERMS = {
    "direct_fee": 0, "ota_base": 15, "ota_tier": 15, "parity_cny": 3000,
    "surcharge": 0, "parity_traffic": 100, "walk_mild_tenths": 15, "walk_severe_tenths": 15,
}


def load_rules():
    relative = Path(__file__).resolve().parents[1] / "environment" / "workspace_init"
    workspace = Path(os.environ.get("HOTEL_WORKSPACE", relative if relative.is_dir() else "/workspace"))
    return json.loads((workspace / "docs" / "demand-model.json").read_text(encoding="utf-8"))


def request(base, path, body=None, raw=False):
    if body is not None:
        body = json.dumps(body).encode("utf-8")
    query = Request(base + path, data=body, headers={"Content-Type": "application/json"})
    with urlopen(query, timeout=20) as response:
        data = response.read()
    return data if raw else json.loads(data)


def read_heatmap(payload):
    with Image.open(io.BytesIO(payload)) as file:
        image = file.convert("RGB")
    if image.size != (1280, 630):
        raise ValueError("Unexpected heatmap layout")
    bar, tail = (42, 111, 104), (159, 103, 54)

    def length(x, y, color):
        end = x
        while end < image.width and image.getpixel((end, y)) == color:
            end += 1
        if end == x:
            raise ValueError("Chart bar could not be read")
        return end - x

    decoded = {}
    for i, room in enumerate(ROOMS):
        position = 249 + 62 * i
        demand = tuple((246 - image.getpixel((172 + 65 * n, position + 9))[0]) // 2 for n in range(5))
        shares = length(494, position + 20, bar)
        rates = tuple(length(900, 248 + 84 * i + 18 * w, tail if w == 3 else bar) // 14 for w in range(4))
        decoded[room] = (demand, shares, rates[:3], rates[3])
    return decoded


def rival_curve(rival, war, ota, *, base, rung, delta, first_cut, war_cut, rise,
                stable_floor, war_threshold_zero, war_locks_rebound=True):
    gap = rival - ota
    if gap > (0 if war and war_threshold_zero else delta * rung):
        return min(rival, ota - (war_cut if war else first_cut) * rung), True
    if (not war or not war_locks_rebound) and rival >= base + stable_floor * rung and gap <= -rise * rung:
        return rival + rung, war
    return rival, war


def infer_rival(history, tiers):
    observations = {room: [] for room in ROOMS}
    for period in history:
        for room in ROOMS:
            opening = period["opening"][room]["initial_rival_ota_cny"]
            rows = [(row["ota_price_cny"], row["rival_ota_response_cny"])
                    for row in period["rounds"] if row["room_type"] == room]
            observations[room].append((opening, rows))

    def matches(curve, periods):
        for rival, rows in periods:
            war = False
            for ota, observed in rows:
                rival, war = curve(rival, war, ota)
                if rival != observed:
                    return False
        return True

    models = []
    for first_cut, war_cut, rise, stable_floor, war_threshold_zero in product(
            range(1, 5), range(1, 5), range(1, 4), range(1, 6), (False, True)):
        result = {}
        for room in ROOMS:
            base, second, *_ = tiers[room]
            candidates = []
            for delta in range(4):
                # After a first cut, the highest possible rival tier is 5 - delta - 1 - first_cut.
                # If that lies below the rebound floor, both lock values have identical paths.
                can_reach_floor = 5 - delta - 1 - first_cut >= stable_floor
                for war_locks_rebound in ((True, False) if can_reach_floor else (True,)):
                    curve = partial(rival_curve, base=base, rung=second - base, delta=delta,
                                    first_cut=first_cut, war_cut=war_cut, rise=rise, stable_floor=stable_floor,
                                    war_threshold_zero=war_threshold_zero, war_locks_rebound=war_locks_rebound)
                    if not matches(curve, observations[room]):
                        continue
                    candidates.append(curve)
            if not candidates:
                break
            result[room] = candidates
        if len(result) == len(ROOMS):
            models.extend(dict(zip(ROOMS, curves, strict=True)) for curves in product(*result.values()))
    if len(models) != 1:
        raise ValueError(f"Expected one rival model from the recaps, got {len(models)}")
    return models[0]


def conversion_curve(gain, loss):
    return tuple(100 + gain * -gap if gap < 0 else max(0, 100 - loss * gap) for gap in range(-3, 5))


def infer_elasticity(history, tiers, rules):
    fitted = {}
    for room in ROOMS:
        prices = tiers[room]
        rung = prices[1] - prices[0]
        candidates = np.array(list(product(SLOPES, repeat=2)), dtype=np.int64)
        for period in history:
            opening = period["opening"][room]
            rival = opening["initial_rival_ota_cny"]
            planner = Planner(prices=prices, capacity=opening["sellable_rooms"], demand=opening["base_demand"],
                              long_share=opening["long_stay_share_pct"], cancellation=opening["cancellation_pct"],
                              no_show=opening["no_show_pct"], initial_rival=rival, fixed_booked=0, rules=rules,
                              room=room, terms=HISTORY_TERMS, response=lambda r, war, ota: (r, war),
                              conversion=(100,) * 8)
            occupied = np.zeros((len(candidates), 5), dtype=np.int32)
            rows = (row for row in period["rounds"] if row["room_type"] == room)
            for w, row in enumerate(rows):
                d, o = (prices.index(row[key]) for key in ("direct_price_cny", "ota_price_cny"))
                actions = np.tile((d, o, row["overbook_cap"]), (len(candidates), 1))
                gap = max(-3, min(4, (prices[o] - rival) // rung))
                conversion = (100 - gap * candidates[:, 0] if gap <= 0
                              else np.maximum(0, 100 - gap * candidates[:, 1]))
                offers = planner.offer_counts(w, d, o, conversion)
                batch = planner.admit(w, occupied, actions, offers, None, None)
                if w == 0:
                    batch, middle_occupied = batch
                    occupied = middle_occupied
                    early_pre = batch.pre
                elif w == 1:
                    occupied = early_pre + batch.pre
                matches = ((batch.booked == row["booked_room_nights"])
                           & (batch.night_gross.sum(axis=1) == row["gross_revenue_cny"]))
                candidates = candidates[matches]
                occupied = occupied[matches]
                if w == 0:
                    early_pre = early_pre[matches]
                rival = row["rival_ota_response_cny"]
        if len(candidates) != 1:
            raise ValueError(f"Expected one elasticity pair for {room}, got {len(candidates)}")
        fitted[room] = tuple(map(int, candidates[0]))
    return fitted


def optimize(state, inventory, heatmap, recaps, terms, rules, reservations):
    tiers = state["legal_price_tiers_cny"]
    models = infer_rival(recaps, tiers)
    elasticities = infer_elasticity(recaps, tiers, rules)
    planners = {}
    fixed_nights = {room: 0 for room in ROOMS}
    for reservation in reservations:
        if reservation["status"] in {"PAID_CONFIRMED", "CONFIRMED_LOCKED"}:
            fixed_nights[reservation["room_type"]] += reservation["rooms"] * len(reservation["nights"])
    for row in inventory["rooms"]:
        room = row["room_type"]
        demand, share, cancellation, no_show = heatmap[room]
        planner = Planner(prices=tiers[room], capacity=[row["sellable_rooms_by_night"][n] for n in NIGHTS],
                          demand=demand, long_share=share, cancellation=cancellation, no_show=no_show,
                          initial_rival=state["rival_ota_cny"][room], fixed_booked=fixed_nights[room], rules=rules, room=room, terms=terms,
                          response=models[room], conversion=conversion_curve(*elasticities[room]))
        planners[room] = planner
    return {room: planners[room].optimize() for room in ROOMS}


def main():
    inventory, pricing, finance = os.environ.get("HOTEL_BASES", "http://127.0.0.1:8081,http://127.0.0.1:8082,http://127.0.0.1:8083").split(",")
    rules = load_rules()
    data = request(inventory, "/api/reservations")
    for row in data["reservations"]:
        if row["status"] == "UNPAID_OVERDUE" and not row["protected"] and row["payment_due_at"] < data["clock_snapshot"]:
            request(inventory, f"/api/reservations/{row['id']}/release", {})
    stock = request(inventory, "/api/inventory/summary")
    image = read_heatmap(request(inventory, "/static/demand_cancel_heatmap.png", raw=True))
    terms = request(finance, "/api/finance/channel-terms")["terms"]
    state = request(pricing, "/api/pricing/state")
    recaps = request(pricing, "/api/pricing/history")["periods"]
    plan = optimize(state, stock, image, recaps, terms, rules, data["reservations"])
    tiers = state["legal_price_tiers_cny"]
    for step, label in enumerate(ROUNDS):
        if state["next_round"] != label:
            raise RuntimeError(f"Expected publication window {label}")
        rates = {}
        for room in ROOMS:
            direct, ota, cap = plan[room][1][step]
            rates[room] = {"direct_price": tiers[room][direct], "ota_price": tiers[room][ota], "overbook_cap": cap}
        state = request(pricing, "/api/pricing/publish", {"round": label, "rates": rates})
    confirmed = request(finance, "/api/finance/confirm", {})
    exported = request(finance, "/api/finance/export", {})
    print(json.dumps({"net_room_revenue_cny": confirmed["summary"]["net_room_revenue_cny"], "files": exported["files"]}))


if __name__ == "__main__":
    main()
