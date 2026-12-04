"""Generate the eight operating recaps from the native market engine."""

import sys
from pathlib import Path


SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES))
from engine_bridge import evaluate_hotel  # noqa: E402
from hotel_model import ROOMS, ROUNDS, history_market  # noqa: E402
from ledger import display_row, json_text  # noqa: E402


HOLIDAYS = ("元旦", "春节", "清明", "五一", "端午", "暑期", "中秋", "重阳")


def history_actions(period, room, m):
    delta = m.threshold // m.rung
    ota = (
        (5, 5, 3 - delta),
        (4, 5, 4 - delta),
        (5, 2 - delta, 1 - (delta == 1)),
        (4 - delta, 2 - delta, 1),
        (4 - delta, 0, 0),
        (5 - delta, 4 - delta, 2 - delta),
        (5, 5, 2) if room == 0 else (2, 0, 2),
        (4 - delta, 4 - delta, 3 - delta),
    )[period]
    direct = ((2 + period + room) % 6, (4 + room) % 6, (4 + period) % 6)
    caps = ((period + room) % 5 + 1, (period + 2 * room) % 6, (2 * period + room + 3) % 7)
    if (period, room) == (0, 1):
        direct, caps = (5, 5, 3), (2, 3, 5)
    return tuple(zip(direct, ota, caps))


def build(engine=None):
    periods = []
    for period, label in enumerate(HOLIDAYS):
        opening = {}
        markets = [history_market(period, i) for i in range(len(ROOMS))]
        plans = [history_actions(period, i, m) for i, m in enumerate(markets)]
        for room, m in zip(ROOMS, markets):
            opening[room] = {"initial_rival_ota_cny": m.initial_rival, "sellable_rooms": m.capacity,
                             "base_demand": m.demand, "long_stay_share_pct": m.long_share,
                             "cancellation_pct": m.cancellation, "no_show_pct": m.no_show}
        recorded = evaluate_hotel(markets, plans, engine)
        rows = [display_row([w, room, *recorded[i][j]]) for j, w in enumerate(ROUNDS) for i, room in enumerate(ROOMS)]
        periods.append({"period": f"M-{len(HOLIDAYS) - period}", "holiday": label, "opening": opening, "rounds": rows})
    return periods


if __name__ == "__main__":
    with (SERVICES / "history.json").open("w", encoding="utf-8", newline="\n") as file:
        file.write(json_text(build()))
