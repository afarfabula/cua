/* Integer market and branch-and-bound search. All money is computed in fen. */
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { NIGHTS = 5, WINDOWS = 3, CHANNELS = 2, TIERS = 6, CAPS = 7, RIVALS = 8, FREE_MAX = 64,
       ROOMS = 3, TAIL_MAX = FREE_MAX + CAPS - 1 };
enum { ALL_CAPS = 0, ZERO_CAP = 1, HIGH_CAP = 2, GREEDY = 3 };

typedef struct { int start, length, night, weight; } Span;
typedef struct { int direct, ota, cap; } Action;
typedef struct {
    int direct_fee, ota_base, ota_tier, share_boundary, parity, surcharge, traffic;
    int walk_mild, walk_cliff, walk_severe, walk_extra;
} Terms;
typedef struct {
    int price[TIERS], capacity[NIGHTS], demand[NIGHTS], long_share, cancel[WINDOWS];
    int no_show, rival, threshold, fixed_booked, static_rival, rung, mix[6], conversion[8];
    Terms terms;
} Market;
typedef struct {
    int booked[CHANNELS][NIGHTS], pre_arrivals[NIGHTS], final_by_channel[CHANNELS][NIGHTS];
    int arrivals[NIGHTS], count[CHANNELS], ota_booked, rooms, drops, rival;
    Action action;
} Batch;
typedef struct { int count[7][CHANNELS]; } Offers;
typedef struct { int room_nights, cancelled, walks, gross, fee, walk_cost, net; } Line;
typedef struct {
    int arrivals[NIGHTS], gross[NIGHTS], booked, ota_booked, base_value, tier_delta;
} Prefix;
typedef struct {
    int value, slack, tier_delta, walks[NIGHTS], severe_delta[NIGHTS];
    Action plan[WINDOWS];
} Candidate;
typedef struct {
    Candidate *items;
    size_t length, capacity;
    int cutoff;
} Frontier;
typedef struct {
    Market m;
    Offers supply[WINDOWS][RIVALS][TIERS][TIERS];
    int tail_bound[RIVALS][NIGHTS][FREE_MAX][TAIL_MAX];
    int tail_arrivals[TAIL_MAX];
} Desk;

static const Span spans[WINDOWS][7] = {
    {{2,1,2,100},{1,1,1,100},{3,1,3,100},{0,1,0,100},{4,1,4,100},{1,2,2,24}},
    {{1,3,2,100},{0,4,1,75},{1,4,3,75}},
    {{0,2,0,35},{3,2,4,35},{2,1,2,100},{1,1,1,100},{3,1,3,100},{0,1,0,100},{4,1,4,100}},
};
static const int span_count[WINDOWS] = {6, 3, 7};
static const int direct_curve[WINDOWS][TIERS] = {
    {85,66,49,35,22,12}, {125,118,109,97,79,59}, {53,49,45,40,32,23},
};
static const int ota_curve[WINDOWS][TIERS] = {
    {110,92,74,57,40,26}, {145,137,127,114,94,69}, {68,64,58,52,43,34},
};
static const int cap_priority[CAPS] = {3,2,4,1,5,0,6};

static int min(int a, int b) { return a < b ? a : b; }
static int max(int a, int b) { return a > b ? a : b; }

static int inverted(const Market *m, int direct, int ota) {
    return m->price[direct] < m->price[ota] - m->terms.parity;
}

static int rival_price(const Market *m, int index) {
    return m->price[0] + (index - 2) * m->rung;
}

static int rival_index(const Market *m, int price) {
    return (price - m->price[0]) / m->rung + 2;
}

static void prepare(Desk *desk) {
    const Market *m = &desk->m;
    for (int w = 0; w < WINDOWS; ++w) {
        for (int r = 0; r < RIVALS; ++r) {
            for (int d = 0; d < TIERS; ++d) {
                for (int o = 0; o < TIERS; ++o) {
                    int conv = m->conversion[max(0, min(7, o - (r - 2) + 3))];
                    int traffic = inverted(m, d, o) ? m->terms.traffic : 100;
                    Offers *offers = &desk->supply[w][r][d][o];
                    for (int s = 0; s < span_count[w]; ++s) {
                        const Span *span = &spans[w][s];
                        int base = m->demand[span->night] * span->weight *
                            (span->length > 1 ? m->long_share : 100 - m->long_share);
                        offers->count[s][0] = (int)((long long)base * direct_curve[w][d] * m->mix[2 * w] / 100000000LL);
                        offers->count[s][1] = (int)((long long)base * ota_curve[w][o] * conv * traffic * m->mix[2 * w + 1] / 1000000000000LL);
                    }
                }
            }
        }
    }
}

static int drop_count(int rooms, int cancellation) {
    return (rooms * cancellation + 50) / 100;
}

static Batch register_batch(const Desk *desk, int w, int r, const int occupied[NIGHTS], Action a) {
    const Market *m = &desk->m;
    const Offers *offers = &desk->supply[w][r][a.direct][a.ota];
    Batch batch = {0};
    int remaining[NIGHTS];
    for (int n = 0; n < NIGHTS; ++n) remaining[n] = m->capacity[n] + a.cap - occupied[n];
    batch.action = a;
    batch.rival = r;
    if (!m->static_rival) {
        int gap = rival_price(m, r) - m->price[a.ota];
        if (gap > m->threshold) batch.rival = min(r, a.ota);
        else if (r >= 5 && gap <= -2 * m->rung) batch.rival = r + 1;
    }
    for (int s = 0; s < span_count[w]; ++s) {
        const Span *span = &spans[w][s];
        int end = span->start + span->length;
        for (int c = 0; c < CHANNELS; ++c) {
            int rooms = offers->count[s][c];
            for (int n = span->start; n < end && rooms > 0; ++n) rooms = min(rooms, remaining[n]);
            if (rooms <= 0) continue;
            int drops = drop_count(rooms, m->cancel[w]);
            int pre_arrivals = rooms - drops;
            int arrivals = pre_arrivals - drop_count(pre_arrivals, m->no_show);
            batch.count[c] += arrivals * span->length;
            if (c == 1) batch.ota_booked += rooms * span->length;
            batch.rooms += rooms * span->length;
            batch.drops += (rooms - arrivals) * span->length;
            for (int n = span->start; n < end; ++n) {
                remaining[n] -= rooms;
                batch.booked[c][n] += rooms;
                batch.pre_arrivals[n] += pre_arrivals;
                batch.final_by_channel[c][n] += arrivals;
                batch.arrivals[n] += arrivals;
            }
        }
    }
    return batch;
}

static void occupancy(const Batch batches[WINDOWS], int w, int occupied[NIGHTS]) {
    for (int n = 0; n < NIGHTS; ++n) {
        occupied[n] = w == 1 ? batches[0].booked[0][n] + batches[0].booked[1][n] :
            w == 2 ? batches[0].pre_arrivals[n] + batches[1].pre_arrivals[n] : 0;
    }
}

static int compensation(const Market *m, int adr, int walks) {
    return walks >= m->terms.walk_cliff ? adr * m->terms.walk_severe / 10 + m->terms.walk_extra * 100 :
        adr * m->terms.walk_mild / 10;
}

static int settled_price(const Market *m, int tier, int rate) {
    return m->price[tier] * (100 - rate);
}

static int batch_value(const Market *m, const Batch *b, int ota_rate) {
    Action a = b->action;
    int ota_fee = ota_rate + (inverted(m, a.direct, a.ota) ? m->terms.surcharge : 0);
    return b->count[0] * settled_price(m, a.direct, m->terms.direct_fee) +
        b->count[1] * settled_price(m, a.ota, ota_fee);
}

static Prefix combine(const Market *m, const Batch *early, const Batch *middle) {
    Prefix prefix = {0};
    prefix.booked = m->fixed_booked;
    const Batch *batches[] = {early, middle};
    for (int i = 0; i < 2; ++i) {
        const Batch *b = batches[i];
        prefix.booked += b->rooms;
        prefix.ota_booked += b->ota_booked;
        prefix.base_value += batch_value(m, b, m->terms.ota_base);
        prefix.tier_delta += b->count[1] * m->price[b->action.ota] * (m->terms.ota_tier - m->terms.ota_base);
        for (int n = 0; n < NIGHTS; ++n) {
            prefix.arrivals[n] += b->arrivals[n];
            prefix.gross[n] += b->final_by_channel[0][n] * m->price[b->action.direct] +
                b->final_by_channel[1][n] * m->price[b->action.ota];
        }
    }
    return prefix;
}

/* The final round has two disjoint pair stays followed by one solo cohort per
 * night. Its search projection needs only booked totals and final arrivals. */
static Candidate terminal(const Desk *desk, const Prefix *prefix, int rival, const int occupied[NIGHTS], Action action) {
    const Market *m = &desk->m;
    const Offers *offers = &desk->supply[2][rival][action.direct][action.ota];
    const int solo_index[NIGHTS] = {5, 3, 2, 4, 6};
    int free[NIGHTS], final[CHANNELS][NIGHTS] = {{0}}, booked[CHANNELS] = {0}, paid[CHANNELS] = {0};
    for (int n = 0; n < NIGHTS; ++n) free[n] = max(0, m->capacity[n] + action.cap - occupied[n]);
    for (int s = 0; s < 2; ++s) {
        int n = spans[2][s].start;
        int available = min(free[n], free[n + 1]);
        for (int c = 0; c < CHANNELS; ++c) {
            int rooms = min(available, offers->count[s][c]);
            available -= rooms;
            free[n] -= rooms;
            free[n + 1] -= rooms;
            booked[c] += 2 * rooms;
            final[c][n] = final[c][n + 1] = desk->tail_arrivals[rooms];
        }
    }
    int p = m->price[action.direct], q = m->price[action.ota];
    Candidate candidate = {.value = prefix->base_value};
    for (int n = 0; n < NIGHTS; ++n) {
        int s = solo_index[n];
        int direct = min(free[n], offers->count[s][0]);
        int ota = min(free[n] - direct, offers->count[s][1]);
        booked[0] += direct;
        booked[1] += ota;
        int pay_direct = final[0][n] + desk->tail_arrivals[direct];
        int pay_ota = final[1][n] + desk->tail_arrivals[ota];
        paid[0] += pay_direct;
        paid[1] += pay_ota;
        int arrivals = prefix->arrivals[n] + pay_direct + pay_ota;
        int walks = arrivals - m->capacity[n];
        if (walks <= 0) continue;
        int gross = prefix->gross[n] + pay_direct * p + pay_ota * q;
        int adr = gross * 100 / arrivals;
        int mild = adr * m->terms.walk_mild / 10;
        candidate.walks[n] = walks;
        candidate.value -= walks * mild;
        int delta = walks * (adr * m->terms.walk_severe / 10 + m->terms.walk_extra * 100 - mild);
        if (walks >= m->terms.walk_cliff) candidate.value -= delta;
        else candidate.severe_delta[n] = delta;
    }
    candidate.slack = (prefix->ota_booked + booked[1]) * 100 -
        (prefix->booked + booked[0] + booked[1]) * m->terms.share_boundary;
    candidate.tier_delta = prefix->tier_delta + paid[1] * q * (m->terms.ota_tier - m->terms.ota_base);
    int rate = m->terms.ota_base + (inverted(m, action.direct, action.ota) ? m->terms.surcharge : 0);
    candidate.value += paid[0] * p * (100 - m->terms.direct_fee) + paid[1] * q * (100 - rate);
    return candidate;
}

static int room_walks(const Market *m, const Batch *batches, int length, int night) {
    int arrivals = 0;
    for (int i = 0; i < length; ++i) arrivals += batches[i].arrivals[night];
    return max(0, arrivals - m->capacity[night]);
}

static void count_bookings(const Market *m, const Batch *batches, int length, int *ota, int *total) {
    *total += m->fixed_booked;
    for (int i = 0; i < length; ++i) {
        *ota += batches[i].ota_booked;
        *total += batches[i].rooms;
    }
}

static int settle(const Market *m, const Batch batches[WINDOWS], int length, int slack,
                  const int hotel_walks[NIGHTS], Line *lines) {
    int net = 0;
    int rate = slack > 0 ? m->terms.ota_tier : m->terms.ota_base;
    for (int i = 0; i < length; ++i) {
        const Batch *b = &batches[i];
        int value = batch_value(m, b, rate);
        net += value;
        if (lines != NULL) {
            int gross = (m->price[b->action.direct] * b->count[0] + m->price[b->action.ota] * b->count[1]) * 100;
            lines[i] = (Line){b->rooms, b->drops, 0, gross, gross - value, 0, value};
        }
    }
    for (int n = 0; n < NIGHTS; ++n) {
        int arrivals = 0;
        for (int i = 0; i < length; ++i) arrivals += batches[i].arrivals[n];
        int walks = arrivals - m->capacity[n];
        if (walks <= 0) continue;
        int gross = 0;
        for (int i = 0; i < length; ++i) {
            const Batch *b = &batches[i];
            gross += b->final_by_channel[0][n] * m->price[b->action.direct] +
                b->final_by_channel[1][n] * m->price[b->action.ota];
        }
        int cost = compensation(m, gross * 100 / arrivals, hotel_walks[n]);
        net -= cost * walks;
        if (lines == NULL) continue;
        for (int i = length - 1; i >= 0 && walks > 0; --i) {
            int assigned = min(walks, batches[i].arrivals[n]);
            lines[i].walks += assigned;
            lines[i].walk_cost += assigned * cost;
            lines[i].net -= assigned * cost;
            walks -= assigned;
        }
    }
    return net;
}

/* Relax each final night independently and charge the lowest possible walk
 * cost. Offers are capped by both the remaining allotment and market demand. */
static void prepare_tail_bound(Desk *desk) {
    const Market *m = &desk->m;
    int minimum_walk_cost = m->price[0] * 100 * min(m->terms.walk_mild, m->terms.walk_severe) / 10;
    for (int rooms = 0; rooms < TAIL_MAX; ++rooms) {
        int pre = rooms - drop_count(rooms, m->cancel[2]);
        desk->tail_arrivals[rooms] = pre - drop_count(pre, m->no_show);
    }
    for (int r = 0; r < RIVALS; ++r) {
        for (int n = 0; n < NIGHTS; ++n) {
            int value_by_volume[TAIL_MAX] = {0};
            for (int d = 0; d < TIERS; ++d) {
                for (int o = 0; o < TIERS; ++o) {
                    int count[CHANNELS] = {0};
                    for (int s = 0; s < span_count[2]; ++s) {
                        if (n < spans[2][s].start || n >= spans[2][s].start + spans[2][s].length) continue;
                        for (int c = 0; c < CHANNELS; ++c) {
                            int rooms = desk->supply[2][r][d][o].count[s][c];
                            rooms -= drop_count(rooms, m->cancel[2]);
                            count[c] += rooms - drop_count(rooms, m->no_show);
                        }
                    }
                    int fee = min(m->terms.ota_base, m->terms.ota_tier) +
                        (inverted(m, d, o) ? m->terms.surcharge : 0);
                    int p = settled_price(m, d, m->terms.direct_fee), q = settled_price(m, o, fee);
                    if (q > p) {
                        int swap = p; p = q; q = swap;
                        swap = count[0]; count[0] = count[1]; count[1] = swap;
                    }
                    for (int volume = 1; volume <= min(count[0] + count[1], TAIL_MAX - 1); ++volume) {
                        int first = min(count[0], volume);
                        int value = first * p + (volume - first) * q;
                        value_by_volume[volume] = max(value_by_volume[volume], value);
                    }
                }
            }
            for (int free = 0; free < FREE_MAX; ++free) {
                int upper = 0;
                for (int volume = 1; volume < TAIL_MAX; ++volume) {
                    upper = max(upper, value_by_volume[volume] - max(0, volume - free) * minimum_walk_cost);
                    desk->tail_bound[r][n][free][volume] = upper;
                }
            }
        }
    }
}

static int bound(const Desk *desk, const Batch batches[WINDOWS], const int occupied[NIGHTS], int max_cap) {
    const Market *m = &desk->m;
    int rate = min(m->terms.ota_base, m->terms.ota_tier);
    int total = batch_value(m, &batches[0], rate) + batch_value(m, &batches[1], rate);
    int r = batches[1].rival;
    for (int n = 0; n < NIGHTS; ++n) {
        int free = m->capacity[n] - batches[0].arrivals[n] - batches[1].arrivals[n];
        int limit = max(0, m->capacity[n] + max_cap - occupied[n]);
        total += desk->tail_bound[r][n][max(0, free)][limit];
        if (free < 0) total += free * (m->price[0] * 100 * min(m->terms.walk_mild, m->terms.walk_severe) / 10);
    }
    return total;
}

static int caps(int mode) { return mode == ZERO_CAP || mode == HIGH_CAP ? 1 : CAPS; }
static int cap_at(int mode, int index) {
    return mode == ZERO_CAP ? 0 : mode == HIGH_CAP ? 6 : cap_priority[index];
}

static int same_admissions(const Batch *a, const Batch *b) {
    return memcmp(a->booked, b->booked, sizeof(a->booked)) == 0 &&
        memcmp(a->pre_arrivals, b->pre_arrivals, sizeof(a->pre_arrivals)) == 0 &&
        memcmp(a->final_by_channel, b->final_by_channel, sizeof(a->final_by_channel)) == 0;
}

static void append(Frontier *frontier, Candidate candidate) {
    if (frontier->length == frontier->capacity) {
        frontier->capacity = frontier->capacity ? 2 * frontier->capacity : 1024;
        Candidate *items = realloc(frontier->items, frontier->capacity * sizeof(*items));
        if (items == NULL) exit(EXIT_FAILURE);
        frontier->items = items;
    }
    frontier->items[frontier->length++] = candidate;
}

static int search(Desk *desk, int mode, const Action *fixed, int optimistic,
                  Frontier *frontier, Action best[WINDOWS]) {
    const Market *m = &desk->m;
    int value = INT_MIN, initial = rival_index(m, m->rival), empty[NIGHTS] = {0};
    Batch b[WINDOWS];
    if (mode == GREEDY) {
        int rival = initial;
        for (int w = 0; w < WINDOWS; ++w) {
            int occupied[NIGHTS], best_round = INT_MIN;
            Batch selected = {0};
            occupancy(b, w, occupied);
            for (int d = TIERS - 1; d >= 0; --d) for (int o = TIERS - 1; o >= 0; --o) {
                for (int k = 0; k < CAPS; ++k) {
                    Action a = {d, o, cap_at(mode, k)};
                    b[w] = register_batch(desk, w, rival, occupied, a);
                    int walks[NIGHTS], ota = 0, total = 0;
                    for (int n = 0; n < NIGHTS; ++n) walks[n] = room_walks(m, b, w + 1, n);
                    count_bookings(m, b, w + 1, &ota, &total);
                    int candidate = settle(m, b, w + 1, ota * 100 - total * m->terms.share_boundary, walks, NULL);
                    if (candidate > best_round) { best_round = candidate; selected = b[w]; }
                }
            }
            b[w] = selected;
            best[w] = selected.action;
            rival = selected.rival;
            value = best_round;
        }
        return value;
    }
    int max_cap = mode == ZERO_CAP ? 0 : 6;
    for (int d0 = TIERS - 1; d0 >= 0; --d0) for (int o0 = TIERS - 1; o0 >= 0; --o0) {
        Batch seen_early[CAPS];
        for (int k0 = 0; k0 < caps(mode); ++k0) {
            Action a0 = {d0, o0, cap_at(mode, k0)};
            if (fixed != NULL && (a0.direct != fixed->direct || a0.ota != fixed->ota || a0.cap != fixed->cap)) continue;
            b[0] = register_batch(desk, 0, initial, empty, a0);
            seen_early[k0] = b[0];
            int duplicate = 0;
            if (fixed == NULL)
                for (int j = 0; j < k0; ++j) duplicate |= same_admissions(&b[0], &seen_early[j]);
            if (duplicate) continue;
            int before_mid[NIGHTS];
            occupancy(b, 1, before_mid);
            for (int d1 = TIERS - 1; d1 >= 0; --d1) for (int o1 = TIERS - 1; o1 >= 0; --o1) {
                Batch seen_mid[CAPS];
                for (int k1 = 0; k1 < caps(mode); ++k1) {
                    Action a1 = {d1, o1, cap_at(mode, k1)};
                    b[1] = register_batch(desk, 1, b[0].rival, before_mid, a1);
                    seen_mid[k1] = b[1];
                    duplicate = 0;
                    for (int j = 0; j < k1; ++j) duplicate |= same_admissions(&b[1], &seen_mid[j]);
                    if (duplicate) continue;
                    int before_late[NIGHTS];
                    occupancy(b, 2, before_late);
                    if (bound(desk, b, before_late, max_cap) <= (frontier ? frontier->cutoff : value)) continue;
                    Prefix prefix = combine(m, &b[0], &b[1]);
                    for (int d2 = TIERS - 1; d2 >= 0; --d2) for (int o2 = TIERS - 1; o2 >= 0; --o2) {
                        for (int k2 = 0; k2 < caps(mode); ++k2) {
                            Action a2 = {d2, o2, cap_at(mode, k2)};
                            Candidate candidate = terminal(desk, &prefix, b[1].rival, before_late, a2);
                            if (frontier != NULL) {
                                if (candidate.value > frontier->cutoff) {
                                    candidate.plan[0] = a0;
                                    candidate.plan[1] = a1;
                                    candidate.plan[2] = a2;
                                    append(frontier, candidate);
                                }
                                continue;
                            }
                            int net = candidate.value;
                            if (!optimistic) {
                                if (candidate.slack > 0) net -= candidate.tier_delta;
                            }
                            if (net > value) {
                                value = net;
                                best[0] = a0; best[1] = a1; best[2] = a2;
                            }
                        }
                    }
                }
            }
        }
    }
    return value;
}

static int read_market(Market *m) {
    for (int i = 0; i < TIERS; ++i) if (scanf("%d", &m->price[i]) != 1) return 0;
    m->rung = m->price[1] - m->price[0];
    if (m->rung <= 0) return 0;
    for (int i = 0; i < NIGHTS; ++i) if (scanf("%d", &m->capacity[i]) != 1 || m->capacity[i] < 0 || m->capacity[i] >= FREE_MAX) return 0;
    for (int i = 0; i < NIGHTS; ++i) if (scanf("%d", &m->demand[i]) != 1) return 0;
    if (scanf("%d", &m->long_share) != 1) return 0;
    for (int i = 0; i < WINDOWS; ++i) if (scanf("%d", &m->cancel[i]) != 1) return 0;
    if (scanf("%d%d%d%d%d", &m->no_show, &m->rival, &m->threshold, &m->fixed_booked, &m->static_rival) != 5 ||
        rival_index(m, m->rival) < 0 || rival_index(m, m->rival) >= RIVALS ||
        rival_price(m, rival_index(m, m->rival)) != m->rival) return 0;
    for (int i = 0; i < 6; ++i) if (scanf("%d", &m->mix[i]) != 1) return 0;
    for (int i = 0; i < 8; ++i) if (scanf("%d", &m->conversion[i]) != 1) return 0;
    Terms *t = &m->terms;
    return scanf("%d%d%d%d%d%d%d%d%d%d%d", &t->direct_fee, &t->ota_base, &t->ota_tier,
                 &t->share_boundary, &t->parity, &t->surcharge, &t->traffic,
                 &t->walk_mild, &t->walk_cliff, &t->walk_severe, &t->walk_extra) == 11;
}

static int read_action(Action *a) {
    return scanf("%d%d%d", &a->direct, &a->ota, &a->cap) == 3 && a->direct >= 0 && a->direct < TIERS &&
        a->ota >= 0 && a->ota < TIERS && a->cap >= 0 && a->cap < CAPS;
}

static void register_plan(const Desk *desk, const Action *plan, int length, Batch batches[WINDOWS]) {
    int occupied[NIGHTS], rival = rival_index(&desk->m, desk->m.rival);
    for (int w = 0; w < length; ++w) {
        occupancy(batches, w, occupied);
        batches[w] = register_batch(desk, w, rival, occupied, plan[w]);
        rival = batches[w].rival;
    }
}

static Candidate project_candidate(Desk *desk, const Action plan[WINDOWS]) {
    Batch batches[WINDOWS];
    int occupied[NIGHTS];
    register_plan(desk, plan, WINDOWS, batches);
    occupancy(batches, 2, occupied);
    Prefix prefix = combine(&desk->m, &batches[0], &batches[1]);
    Candidate candidate = terminal(desk, &prefix, batches[1].rival, occupied, plan[2]);
    memcpy(candidate.plan, plan, sizeof(candidate.plan));
    return candidate;
}

static int hotel_value(const Candidate *a, const Candidate *b, const Candidate *c, int cliff) {
    int value = a->value + b->value + c->value;
    if (a->slack + b->slack + c->slack > 0) value -= a->tier_delta + b->tier_delta + c->tier_delta;
    for (int n = 0; n < NIGHTS; ++n)
        if (a->walks[n] + b->walks[n] + c->walks[n] >= cliff)
            value -= a->severe_delta[n] + b->severe_delta[n] + c->severe_delta[n];
    return value;
}

static int by_value(const void *left, const void *right) {
    const Candidate *a = left, *b = right;
    return (b->value > a->value) - (b->value < a->value);
}

static int by_signature(const void *left, const void *right) {
    const Candidate *a = left, *b = right;
    if (a->slack != b->slack) return a->slack - b->slack;
    if (a->tier_delta != b->tier_delta) return a->tier_delta - b->tier_delta;
    for (int n = 0; n < NIGHTS; ++n) {
        if (a->walks[n] != b->walks[n]) return a->walks[n] - b->walks[n];
        if (a->severe_delta[n] != b->severe_delta[n]) return a->severe_delta[n] - b->severe_delta[n];
    }
    return 0;
}

static void compact(Frontier *frontier, int cliff) {
    for (size_t i = 0; i < frontier->length; ++i)
        for (int n = 0; n < NIGHTS; ++n)
            frontier->items[i].walks[n] = min(cliff, frontier->items[i].walks[n]);
    if (frontier->length < 2) return;
    qsort(frontier->items, frontier->length, sizeof(Candidate), by_signature);
    size_t kept = 1;
    for (size_t i = 1; i < frontier->length; ++i) {
        Candidate *item = &frontier->items[i], *last = &frontier->items[kept - 1];
        if (by_signature(item, last)) frontier->items[kept++] = *item;
        else if (item->value > last->value) *last = *item;
    }
    frontier->length = kept;
    qsort(frontier->items, kept, sizeof(Candidate), by_value);
}

static int join_frontiers(const Frontier frontier[ROOMS], const int upper[ROOMS], int value,
                          int cliff, Action best[ROOMS][WINDOWS]) {
    // Enumerate the smallest two frontiers outside the block-pruned innermost loop.
    int order[ROOMS] = {0, 1, 2};
    for (int i = 0; i < ROOMS; ++i) for (int j = i + 1; j < ROOMS; ++j)
        if (frontier[order[i]].length > frontier[order[j]].length) {
            int tmp = order[i]; order[i] = order[j]; order[j] = tmp;
        }
    int x = order[0], y = order[1], z = order[2];
    enum { BLOCK = 32 };
    size_t blocks = (frontier[z].length + BLOCK - 1) / BLOCK;
    typedef struct { int low_slack, high_tier; } Block;
    Block *bounds = calloc(blocks ? blocks : 1, sizeof(*bounds));
    if (bounds == NULL) exit(EXIT_FAILURE);
    for (size_t k = 0; k < frontier[z].length; ++k) {
        const Candidate *c = &frontier[z].items[k];
        Block *block = &bounds[k / BLOCK];
        if (k % BLOCK == 0) *block = (Block){INT_MAX, INT_MIN};
        block->low_slack = min(block->low_slack, c->slack);
        block->high_tier = max(block->high_tier, c->value - c->tier_delta);
    }
    for (size_t i = 0; i < frontier[x].length; ++i) {
        const Candidate *a = &frontier[x].items[i];
        if (a->value + upper[y] + upper[z] <= value) break;
        for (size_t j = 0; j < frontier[y].length; ++j) {
            const Candidate *b = &frontier[y].items[j];
            int pair_value = a->value + b->value;
            if (pair_value + upper[z] <= value) break;
            int pair_slack = a->slack + b->slack;
            int pair_tier = pair_value - a->tier_delta - b->tier_delta;
            int forced_penalty = 0;
            for (int n = 0; n < NIGHTS; ++n)
                if (a->walks[n] + b->walks[n] >= cliff)
                    forced_penalty += a->severe_delta[n] + b->severe_delta[n];
            for (size_t k = 0; k < frontier[z].length; k += BLOCK) {
                if (pair_value + frontier[z].items[k].value - forced_penalty <= value) break;
                Block block = bounds[k / BLOCK];
                if (pair_slack + block.low_slack > 0 && pair_tier + block.high_tier - forced_penalty <= value) continue;
                for (size_t l = k; l < frontier[z].length && l < k + BLOCK; ++l) {
                    const Candidate *c = &frontier[z].items[l];
                    if (pair_value + c->value - forced_penalty <= value) break;
                    int net = hotel_value(a, b, c, cliff);
                    if (net > value) {
                        value = net;
                        memcpy(best[x], a->plan, sizeof(best[x]));
                        memcpy(best[y], b->plan, sizeof(best[y]));
                        memcpy(best[z], c->plan, sizeof(best[z]));
                    }
                }
            }
        }
    }
    free(bounds);
    return value;
}

static int optimize_hotel(Desk desks[ROOMS], int mode, const Action *fixed[ROOMS], Action best[ROOMS][WINDOWS]) {
    int upper[ROOMS], total_upper = 0, cliff = desks[0].m.terms.walk_cliff;
    Candidate seed[ROOMS][2];
    for (int i = 0; i < ROOMS; ++i) {
        Action plan[WINDOWS];
        upper[i] = search(&desks[i], mode, fixed[i], 1, NULL, plan);
        total_upper += upper[i];
        seed[i][0] = project_candidate(&desks[i], plan);
        search(&desks[i], mode, fixed[i], 0, NULL, plan);
        seed[i][1] = project_candidate(&desks[i], plan);
    }
    int value = INT_MIN;
    for (int i = 0; i < 2; ++i) for (int j = 0; j < 2; ++j) for (int k = 0; k < 2; ++k) {
        int net = hotel_value(&seed[0][i], &seed[1][j], &seed[2][k], cliff);
        if (net > value) {
            value = net;
            memcpy(best[0], seed[0][i].plan, sizeof(best[0]));
            memcpy(best[1], seed[1][j].plan, sizeof(best[1]));
            memcpy(best[2], seed[2][k].plan, sizeof(best[2]));
        }
    }
    // A narrow first pass improves the incumbent. The full gap bounds the
    // maximum permitted loss in any room's optimistic value for a better plan.
    const int seed_margin = 220000;
    int gap = total_upper - value;
    int margin = min(seed_margin, gap);
    while (gap > 0) {
        Frontier frontier[ROOMS] = {{0}};
        for (int i = 0; i < ROOMS; ++i) {
            frontier[i].cutoff = upper[i] - margin;
            search(&desks[i], mode, fixed[i], 1, &frontier[i], NULL);
            compact(&frontier[i], cliff);
        }
        value = join_frontiers(frontier, upper, value, cliff, best);
        for (int i = 0; i < ROOMS; ++i) free(frontier[i].items);
        gap = total_upper - value;
        if (gap <= margin) break;
        margin = gap;
    }
    return value;
}

static void print_plan(const Action plan[WINDOWS]) {
    for (int w = 0; w < WINDOWS; ++w) printf(" %d %d %d", plan[w].direct, plan[w].ota, plan[w].cap);
}

int main(int argc, char **argv) {
    if (argc != 2) return EXIT_FAILURE;
    int jobs;
    if (scanf("%d", &jobs) != 1 || jobs < 1) return EXIT_FAILURE;
    int hotel = strcmp(argv[1], "evaluate_hotel") == 0 || strcmp(argv[1], "optimize_hotel") == 0;
    int evaluate = strcmp(argv[1], "evaluate") == 0 || strcmp(argv[1], "evaluate_hotel") == 0;
    if (!evaluate && strcmp(argv[1], "optimize") != 0 && strcmp(argv[1], "optimize_hotel") != 0) return EXIT_FAILURE;
    int rooms = hotel ? ROOMS : 1;
    Desk *desks = calloc((size_t)rooms, sizeof(*desks));
    if (desks == NULL) return EXIT_FAILURE;
    for (int job = 0; job < jobs; ++job) {
        Action actions[ROOMS][WINDOWS], best[ROOMS][WINDOWS];
        Batch batches[ROOMS][WINDOWS];
        int lengths[ROOMS], mode = ALL_CAPS, ota = 0, total = 0, hotel_walks[NIGHTS] = {0};
        const Action *fixed[ROOMS] = {0};
        if (hotel && !evaluate && (scanf("%d", &mode) != 1 || mode < ALL_CAPS || mode > HIGH_CAP)) return EXIT_FAILURE;
        for (int i = 0; i < rooms; ++i) {
            Desk *desk = &desks[i];
            if (!read_market(&desk->m)) return EXIT_FAILURE;
            prepare(desk);
            if (evaluate) {
                if (scanf("%d", &lengths[i]) != 1 || lengths[i] < 1 || lengths[i] > WINDOWS) return EXIT_FAILURE;
                for (int w = 0; w < lengths[i]; ++w)
                    if (!read_action(&actions[i][w])) return EXIT_FAILURE;
                register_plan(desk, actions[i], lengths[i], batches[i]);
                count_bookings(&desk->m, batches[i], lengths[i], &ota, &total);
                for (int n = 0; n < NIGHTS; ++n)
                    hotel_walks[n] += room_walks(&desk->m, batches[i], lengths[i], n);
            } else if (hotel) {
                const Terms *terms = &desk->m.terms, *shared = &desks[0].m.terms;
                // The upper bound removes only nonnegative settlement penalties.
                if (terms->share_boundary != shared->share_boundary || terms->walk_cliff != shared->walk_cliff ||
                    terms->ota_base > terms->ota_tier || terms->walk_mild > terms->walk_severe || terms->walk_extra < 0)
                    return EXIT_FAILURE;
                int locked;
                if (scanf("%d", &locked) != 1 || locked < 0 || locked > 1) return EXIT_FAILURE;
                if (locked) {
                    if (!read_action(&actions[i][0])) return EXIT_FAILURE;
                    if ((mode == ZERO_CAP && actions[i][0].cap != 0) ||
                        (mode == HIGH_CAP && actions[i][0].cap != 6)) return EXIT_FAILURE;
                    fixed[i] = &actions[i][0];
                }
            }
        }
        if (!hotel && !evaluate && (scanf("%d", &mode) != 1 || mode < ALL_CAPS || mode > GREEDY)) return EXIT_FAILURE;
        if (!evaluate && mode != GREEDY)
            for (int i = 0; i < rooms; ++i) prepare_tail_bound(&desks[i]);
        if (evaluate) {
            for (int i = 0; i < rooms; ++i) {
                const Market *m = &desks[i].m;
                Line lines[WINDOWS];
                int slack = ota * 100 - total * m->terms.share_boundary;
                settle(m, batches[i], lengths[i], slack, hotel_walks, lines);
                for (int w = 0; w < lengths[i]; ++w) {
                    Action a = actions[i][w];
                    Line line = lines[w];
                    printf("%d %d %d %d %d %d %d %d %d %d %d\n", m->price[a.direct], m->price[a.ota], a.cap,
                           rival_price(m, batches[i][w].rival), line.room_nights, line.cancelled, line.walks,
                           line.gross, line.fee, line.walk_cost, line.net);
                }
            }
        } else {
            int value = hotel ? optimize_hotel(desks, mode, fixed, best) : search(desks, mode, NULL, 0, NULL, best[0]);
            printf("%d", value);
            for (int i = 0; i < rooms; ++i) print_plan(best[i]);
            putchar('\n');
        }
    }
    free(desks);
    return EXIT_SUCCESS;
}
