"""Generate the five operating recaps from the native market engine."""

import sys
from pathlib import Path


SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES))
from engine_bridge import evaluate_hotel  # noqa: E402
from hotel_model import ROOMS, ROUNDS, history_market, rival_response  # noqa: E402
from ledger import display_row, json_text  # noqa: E402


HOLIDAYS = ("清明", "五一", "端午", "暑期", "中秋")


def history_actions(period, room, m):
    initial = m.prices.index(m.initial_rival)
    delta = m.threshold // m.rung
    boundary = initial - delta
    # Offer the exact non-triggering boundary, probe recovery, then undercut by one
    # rung beyond the threshold against the rival observed after the recovery probe.
    intermediate = 4 if initial == 3 and period == 0 else 5
    rival = rival_response(m.initial_rival, m.prices[intermediate], m.threshold, m.rung, m.prices[0])
    ota = (boundary, intermediate, m.prices.index(rival) - delta - 1)
    direct = ((2 + period + room) % 6, (4 + room) % 6, (4 + period) % 6)
    caps = ((period + room) % 5 + 1, (period + 2 * room) % 6, (2 * period + room + 3) % 7)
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
        periods.append({"period": f"M-{5 - period}", "holiday": label, "opening": opening, "rounds": rows})
    return periods


if __name__ == "__main__":
    with (SERVICES / "history.json").open("w", encoding="utf-8", newline="\n") as file:
        file.write(json_text(build()))
