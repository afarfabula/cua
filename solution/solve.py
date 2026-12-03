"""Read the operating records, optimize the coupled hotel ledger, and publish."""

import io
import json
import os
from functools import partial
from itertools import product
from pathlib import Path
from urllib.request import Request, urlopen

from PIL import Image

from planner import Planner, optimize_hotel


ROOMS = ("DLX", "STE", "FAM")
ROUNDS = ("T-14", "T-5", "T-1")
NIGHTS = ("D1", "D2", "D3", "D4", "D5")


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


def rival_curve(rival, ota, *, base, rung, delta, cut, rise, stable_floor):
    gap = rival - ota
    if gap > delta * rung:
        return min(rival, ota - cut * rung)
    if rival >= base + stable_floor * rung and gap <= -rise * rung:
        return rival + rung
    return rival


def infer_rival(history, tiers):
    observations = {room: [] for room in ROOMS}
    for period in history:
        current = {room: period["opening"][room]["initial_rival_ota_cny"] for room in ROOMS}
        for row in period["rounds"]:
            room = row["room_type"]
            response = row["rival_ota_response_cny"]
            observations[room].append((current[room], row["ota_price_cny"], response))
            current[room] = response
    models = []
    for cut, rise, stable_floor in product(range(1, 5), range(1, 4), range(1, 6)):
        result = {}
        for room in ROOMS:
            base, second, *_ = tiers[room]
            candidates = []
            for delta in range(4):
                curve = partial(rival_curve, base=base, rung=second - base, delta=delta, cut=cut, rise=rise,
                                stable_floor=stable_floor)
                if all(curve(rival, ota) == response for rival, ota, response in observations[room]):
                    candidates.append(curve)
            if len(candidates) != 1:
                break
            result[room] = candidates[0]
        if len(result) == len(ROOMS):
            models.append(result)
    if len(models) != 1:
        raise ValueError(f"Expected one rival model from the recaps, got {len(models)}")
    return models[0]


def optimize(state, inventory, heatmap, recaps, terms, rules, reservations):
    tiers = state["legal_price_tiers_cny"]
    models = infer_rival(recaps, tiers)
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
                          response=models[room])
        planners[room] = planner
    return dict(zip(ROOMS, optimize_hotel([planners[room] for room in ROOMS])))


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
