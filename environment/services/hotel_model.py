"""Integer demand, stay assignment, and settlement used by the hotel desks."""

from dataclasses import dataclass, replace


ROOMS = ("DLX", "STE", "FAM")
ROUNDS = ("T-14", "T-5", "T-1")
NIGHTS = ("D1", "D2", "D3", "D4", "D5")
PRICES = ((680, 760, 840, 920, 1000, 1080), (1480, 1620, 1760, 1900, 2040, 2180),
          (920, 1020, 1120, 1220, 1320, 1420))
PHYSICAL = (40, 28, 32)
DLX_TARGET_FEN = 14_775_000
STE_TARGET_FEN = 24_400_000
FAM_TARGET_FEN = 18_450_000
TOTAL_GOOD_FEN = 58_050_000
TOTAL_EXCELLENT_FEN = 58_060_000
REVENUE_TARGETS_FEN = {
    "DLX": DLX_TARGET_FEN,
    "STE": STE_TARGET_FEN,
    "FAM": FAM_TARGET_FEN,
    "total_good": TOTAL_GOOD_FEN,
    "total_excellent": TOTAL_EXCELLENT_FEN,
}
REVENUE_TARGETS_CNY = {key: fen / 100 for key, fen in REVENUE_TARGETS_FEN.items()}
HOLIDAY = "2026年国庆"
CLOCK = "2026-09-17 10:00"
SIGNPOST = "注：以上为基础需求热度与历史退订分布；国庆档期最新生效的 OTA 阶梯佣金率、官网价差一致性条款与超售走客升级赔付标准，请查阅收益结算台（8083）财务细则公告。"
CORP = "CORP-ANNUAL-12"
RIVAL_STATIC = 1
RIVAL_MEMORYLESS = 2


def conversion_curve(gain: int, loss: int) -> tuple[int, ...]:
    return tuple(100 + gain * -gap if gap < 0 else max(0, 100 - loss * gap)
                 for gap in range(-3, 5))


@dataclass(frozen=True)
class Terms:
    direct_fee: int = 2
    ota_base: int = 15
    ota_tier: int = 22
    share_boundary: int = 32
    parity_cny: int = 80
    surcharge: int = 8
    parity_traffic: int = 22
    walk_mild_tenths: int = 15
    walk_cliff: int = 3
    walk_severe_tenths: int = 32
    walk_extra_cny: int = 600


NATIONAL = Terms()
ORDINARY = Terms(0, 15, 15, 100, 3000, 0, 100, 15, 99, 15, 0)


@dataclass(frozen=True)
class Market:
    prices: tuple
    capacity: tuple
    demand: tuple
    long_share: int
    cancellation: tuple
    no_show: int
    initial_rival: int
    threshold: int
    fixed_booked: int = 0
    terms: Terms = NATIONAL
    static_rival: int = 0
    mix: tuple = (100, 100, 100, 100, 100, 100)
    conversion: tuple = conversion_curve(25, 25)

    @property
    def rung(self):
        return self.prices[1] - self.prices[0]


DEMAND = ((45, 61, 56, 52, 42), (10, 53, 35, 57, 10), (21, 38, 38, 77, 39))
LONG_SHARE = (63, 52, 65)
CANCELLATION = ((9, 13, 9), (10, 8, 15), (15, 12, 11))
NO_SHOW = (8, 15, 9)
RIVAL = (1080, 2180, 1220)
THRESHOLD = (80, 140, 200)
MIX = ((51, 208, 3, 162, 71, 19), (289, 284, 4, 83, 117, 214), (89, 272, 96, 174, 143, 130))
ELASTICITY = ((45, 50), (35, 30), (40, 55))

# Rows are ID, room type index, room count, zero-based start, length, price, status, deadline.
SEED = (
    (CORP, 1, 12, 0, 5, 1680, "CONFIRMED_LOCKED", None),
    ("PAID-DLX-04", 0, 4, 0, 2, 960, "PAID_CONFIRMED", None),
    ("PAID-STE-02", 1, 2, 3, 2, 2080, "PAID_CONFIRMED", None),
    ("PAID-FAM-03", 2, 3, 1, 3, 1360, "PAID_CONFIRMED", None),
    ("DUE-DLX-03", 0, 3, 2, 2, 1020, "PENDING_WITHIN_DEADLINE", "2026-09-25 18:00"),
    ("DUE-STE-02", 1, 2, 1, 2, 2140, "PENDING_WITHIN_DEADLINE", "2026-09-24 16:00"),
    ("LATE-DLX-10", 0, 10, 1, 3, 0, "UNPAID_OVERDUE", "2026-09-14 18:00"),
    ("LATE-STE-06", 1, 6, 1, 3, 0, "UNPAID_OVERDUE", "2026-09-15 14:00"),
    ("LATE-FAM-08", 2, 8, 1, 3, 0, "UNPAID_OVERDUE", "2026-09-15 18:00"),
)
OVERDUE = frozenset(row[0] for row in SEED if row[6] == "UNPAID_OVERDUE")


def capacity(room, released=()):
    result = [PHYSICAL[room]] * 5
    for identifier, kind, rooms, start, length, *_ in SEED:
        if kind == room and identifier not in released:
            for night in range(start, start + length):
                result[night] -= rooms
    return tuple(result)


def market(room, released=OVERDUE):
    return Market(PRICES[room], capacity(room, released), DEMAND[room], LONG_SHARE[room],
                  CANCELLATION[room], NO_SHOW[room], RIVAL[room], THRESHOLD[room], fixed_booked=confirmed_nights(room),
                  mix=MIX[room], conversion=conversion_curve(*ELASTICITY[room]))


def confirmed_nights(room):
    return sum(count * length for _, kind, count, _, length, _, status, _ in SEED
               if kind == room and status in {"CONFIRMED_LOCKED", "PAID_CONFIRMED"})


def prepaid(room):
    """Return gross and processing fees in fen for the settled pre-booked ledger."""
    gross = fee = 0
    for _, kind, count, _, length, price, status, _ in SEED:
        if kind != room or status not in {"CONFIRMED_LOCKED", "PAID_CONFIRMED"}:
            continue
        gross += count * length * price * 100
        if status == "PAID_CONFIRMED":
            fee += count * length * price * NATIONAL.direct_fee
    return gross, fee


# Cohort order is also admission priority. Demand indices refer to the heatmap nights.
COHORTS = (
    ((2, 1, 2, 100), (1, 1, 1, 100), (3, 1, 3, 100), (0, 1, 0, 100),
     (4, 1, 4, 100), (1, 2, 2, 24)),
    ((1, 3, 2, 100), (0, 4, 1, 75), (1, 4, 3, 75)),
    ((0, 2, 0, 35), (3, 2, 4, 35), (2, 1, 2, 100), (1, 1, 1, 100),
     (3, 1, 3, 100), (0, 1, 0, 100), (4, 1, 4, 100)),
)
DIRECT = ((85, 66, 49, 35, 22, 12), (125, 118, 109, 97, 79, 59), (53, 49, 45, 40, 32, 23))
OTA = ((110, 92, 74, 57, 40, 26), (145, 137, 127, 114, 94, 69), (68, 64, 58, 52, 43, 34))


def rival_step(rival, war_active, ota_price, threshold, rung, lowest=None):
    if rival - ota_price > (0 if war_active else threshold):
        return min(rival, ota_price - (2 if war_active else 1) * rung), True
    if not war_active and lowest is not None and rival >= lowest + 3 * rung and ota_price >= rival + 2 * rung:
        return rival + rung, False
    return rival, war_active


def parity(m, direct, ota):
    return m.prices[direct] < m.prices[ota] - m.terms.parity_cny


def demand_factor(m, rival, ota):
    gap = m.prices[ota] - rival
    tier_gap = gap // m.rung if gap < 0 else (gap + m.rung - 1) // m.rung
    return m.conversion[max(0, min(7, tier_gap + 3))]


def requested(m, w, rival, direct, ota):
    conversion = demand_factor(m, rival, ota)
    traffic = m.terms.parity_traffic if parity(m, direct, ota) else 100
    for start, length, night, weight in COHORTS[w]:
        base = m.demand[night] * weight * (m.long_share if length > 1 else 100 - m.long_share)
        yield (start, length, (base * DIRECT[w][direct] * m.mix[2 * w] // 100_000_000,
                               base * OTA[w][ota] * conversion * traffic * m.mix[2 * w + 1] // 1_000_000_000_000))


@dataclass(frozen=True)
class Round:
    action: tuple
    rival: int
    war_active: bool
    booked: tuple
    cancelled: tuple
    no_shows: tuple

    def arrivals(self, channel, night):
        return self.booked[channel][night] - self.cancelled[channel][night] - self.no_shows[channel][night]


def register(m, previous, action):
    w = len(previous)
    direct, ota, cap = action
    rival = previous[-1].rival if previous else m.initial_rival
    remaining = [physical + cap for physical in m.capacity]
    for prior in previous:
        for n in range(5):
            remaining[n] -= sum(prior.booked[c][n] - (prior.cancelled[c][n] if w == 2 else 0) for c in range(2))
    booked, cancelled = [[0] * 5 for _ in range(2)], [[0] * 5 for _ in range(2)]
    no_shows = [[0] * 5 for _ in range(2)]
    for start, length, offers in requested(m, w, rival, direct, ota):
        span = range(start, start + length)
        for c, offer in enumerate(offers):
            rooms = max(0, min(offer, *(remaining[n] for n in span)))
            drop = (rooms * m.cancellation[w] + 50) // 100
            no_show = ((rooms - drop) * m.no_show + 50) // 100
            for n in span:
                remaining[n] -= rooms
                booked[c][n] += rooms
                cancelled[c][n] += drop
                no_shows[c][n] += no_show
    war_active = previous[-1].war_active if previous else False
    if m.static_rival != RIVAL_STATIC:
        rival, war_active = rival_step(rival, war_active, m.prices[ota], m.threshold, m.rung, m.prices[0])
        if m.static_rival == RIVAL_MEMORYLESS:
            war_active = False
    return Round(tuple(action), rival, war_active, tuple(map(tuple, booked)), tuple(map(tuple, cancelled)),
                 tuple(map(tuple, no_shows)))


# Row metrics after the four action/response columns, money in integer fen.
def walk_counts(m, rounds):
    return tuple(max(0, sum(row.arrivals(c, n) for row in rounds for c in range(2)) - physical)
                 for n, physical in enumerate(m.capacity))


def settle(m, rounds):
    terms = m.terms
    ota_nights = sum(sum(row.booked[1]) for row in rounds)
    total = m.fixed_booked + sum(sum(map(sum, row.booked)) for row in rounds)
    ota_rate = terms.ota_tier if ota_nights * 100 > total * terms.share_boundary else terms.ota_base
    counts = [[sum(row.arrivals(c, n) for n in range(5)) for c in range(2)] for row in rounds]
    walks, compensation = [0] * len(rounds), [0] * len(rounds)
    for n, physical in enumerate(m.capacity):
        arrivals = sum(row.arrivals(c, n) for row in rounds for c in range(2))
        excess = arrivals - physical
        if excess <= 0:
            continue
        adr = sum(row.arrivals(c, n) * m.prices[row.action[c]] * 100
                  for row in rounds for c in range(2)) // arrivals
        per_room = (adr * terms.walk_severe_tenths // 10 + terms.walk_extra_cny * 100
                    if excess >= terms.walk_cliff else adr * terms.walk_mild_tenths // 10)
        for i in reversed(range(len(rounds))):
            row = rounds[i]
            assigned = min(excess, sum(row.arrivals(c, n) for c in range(2)))
            walks[i] += assigned
            compensation[i] += assigned * per_room
            excess -= assigned
    result = []
    for i, (row, (direct_count, ota_count)) in enumerate(zip(rounds, counts)):
        d, o, cap = row.action
        p, q = m.prices[d], m.prices[o]
        gross = (p * direct_count + q * ota_count) * 100
        fee = p * direct_count * terms.direct_fee + q * ota_count * (ota_rate + (terms.surcharge if parity(m, d, o) else 0))
        result.append((p, q, cap, row.rival, sum(map(sum, row.booked)), sum(map(sum, row.cancelled)) + sum(map(sum, row.no_shows)),
                       walks[i], gross, fee, compensation[i], gross - fee - compensation[i]))
    return result


def register_plan(m, actions):
    rounds = []
    for action in actions:
        rounds.append(register(m, rounds, action))
    return rounds


def evaluate(m, actions):
    return settle(m, register_plan(m, actions))


def evaluate_hotel(markets, plans):
    return [evaluate(m, actions) for m, actions in zip(markets, plans, strict=True)]


def history_market(period, room, terms=ORDINARY):
    m = market(room)
    shifts = ((-8, -6, -10, -7, 3), (4, -4, -3, -1, -3), (-4, -8, 2, -5, -6),
              (8, -5, 5, -3, 5), (-3, 3, 4, 2, -8), (6, 2, -7, 4, -5),
              (-2, 7, 5, -8, 8), (3, -7, 6, 5, -2))
    initial_index = (3, 3, 2, 5, 5, 5, 4 if room == 0 else 5, 4)[period]
    locked_rooms = 12 if room == 1 else 0
    return replace(m, capacity=(PHYSICAL[room] - locked_rooms,) * 5,
                   demand=tuple(d + s for d, s in zip(m.demand, shifts[period])),
                   long_share=m.long_share + period - 8, initial_rival=m.prices[initial_index],
                   fixed_booked=locked_rooms * 5, terms=terms)
