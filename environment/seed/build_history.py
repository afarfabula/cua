"""Generate the five operating recaps from the native market engine."""

import sys
from pathlib import Path


SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES))
from engine_bridge import run  # noqa: E402
from hotel_model import ROOMS, ROUNDS, history_market  # noqa: E402
from ledger import display_row, json_text  # noqa: E402


HOLIDAYS = ("清明", "五一", "端午", "暑期", "中秋")


def history_actions(period, room, m):
    initial = m.prices.index(m.initial_rival)
    delta = m.threshold // m.rung
    boundary = initial - delta
    if initial == 3:
        intermediate = 4 if period == 0 and room == 0 else 5
        ota = (boundary, intermediate, boundary - (intermediate == 4))
    elif initial == 2:
        ota = (boundary, 5, boundary - 1)
    else:
        ota = (boundary, boundary - 1, (period + room + 2) % 6)
    direct = ((2 + period + room) % 6, (4 + room) % 6, (4 + period) % 6)
    caps = ((period + room) % 5 + 1, (period + 2 * room) % 6, (2 * period + room + 3) % 7)
    return tuple(zip(direct, ota, caps))


def build(engine=None):
    jobs = []
    periods = []
    for period, label in enumerate(HOLIDAYS):
        opening = {}
        for i, room in enumerate(ROOMS):
            m = history_market(period, i)
            jobs.append((m, history_actions(period, i, m)))
            opening[room] = {"initial_rival_ota_cny": m.initial_rival, "sellable_rooms": m.capacity,
                             "base_demand": m.demand, "long_stay_share_pct": m.long_share,
                             "cancellation_pct": m.cancellation, "no_show_pct": m.no_show}
        periods.append({"period": f"M-{5 - period}", "holiday": label, "opening": opening, "rounds": []})
    recorded = run("evaluate", jobs, engine)
    for period, data in enumerate(periods):
        data["rounds"] = [display_row([w, room, *recorded[period * 3 + i][j]])
                          for j, w in enumerate(ROUNDS) for i, room in enumerate(ROOMS)]
    return periods


if __name__ == "__main__":
    with (SERVICES / "history.json").open("w", encoding="utf-8", newline="\n") as file:
        file.write(json_text(build()))
