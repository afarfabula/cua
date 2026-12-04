/* Integer market and branch-and-bound search. All money is computed in fen. */
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { NIGHTS = 5, WINDOWS = 3, CHANNELS = 2, TIERS = 6, CAPS = 7, RIVALS = 8, WAR_STATES = 2, FREE_MAX = 64,
       TAIL_MAX = FREE_MAX + CAPS - 1 };
enum { ALL_CAPS = 0, ZERO_CAP = 1, HIGH_CAP = 2, GREEDY = 3 };
enum { RIVAL_DYNAMIC = 0, RIVAL_STATIC = 1, RIVAL_MEMORYLESS = 2 };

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
    int arrivals[NIGHTS], count[CHANNELS], ota_booked, rooms, drops, rival, war;
    Action action;
} Batch;
typedef struct { int count[7][CHANNELS]; } Offers;
typedef struct { int room_nights, cancelled, walks, gross, fee, walk_cost, net; } Line;
typedef struct {
    int arrivals[NIGHTS], gross[NIGHTS], booked, ota_booked, base_value, tier_delta;
} Prefix;
typedef struct {
    Market m;
    Offers supply[WINDOWS][RIVALS][TIERS][TIERS];
    int tail_bound[WAR_STATES][RIVALS][NIGHTS][FREE_MAX][TAIL_MAX];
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

static Batch register_batch(const Desk *desk, int w, int r, int war, const int occupied[NIGHTS], Action a) {
    const Market *m = &desk->m;
    const Offers *offers = &desk->supply[w][r][a.direct][a.ota];
    Batch batch = {0};
    int remaining[NIGHTS];
    for (int n = 0; n < NIGHTS; ++n) remaining[n] = m->capacity[n] + a.cap - occupied[n];
    batch.action = a;
    batch.rival = r;
    batch.war = war;
    if (m->static_rival != RIVAL_STATIC) {
        int gap = rival_price(m, r) - m->price[a.ota];
        if (gap > (war ? 0 : m->threshold)) {
            batch.rival = min(r, a.ota + 2 - (war ? 2 : 1));
            batch.war = m->static_rival == RIVAL_DYNAMIC;
        } else if (!war && r >= 5 && gap <= -2 * m->rung) {
            batch.rival = r + 1;
        }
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
static int terminal(const Desk *desk, const Prefix *prefix, int rival, const int occupied[NIGHTS], Action action) {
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
    int net = prefix->base_value;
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
        net -= walks * compensation(m, adr, walks);
    }
    int ota = prefix->ota_booked + booked[1];
    int total = prefix->booked + booked[0] + booked[1];
    if (ota * 100 > total * m->terms.share_boundary)
        net -= prefix->tier_delta + paid[1] * q * (m->terms.ota_tier - m->terms.ota_base);
    int rate = m->terms.ota_base + (inverted(m, action.direct, action.ota) ? m->terms.surcharge : 0);
    return net + paid[0] * p * (100 - m->terms.direct_fee) + paid[1] * q * (100 - rate);
}

static int settle(const Market *m, const Batch batches[WINDOWS], int length, Line *lines) {
    int net = 0;
    int ota = 0, total = m->fixed_booked;
    for (int i = 0; i < length; ++i) {
        ota += batches[i].ota_booked;
        total += batches[i].rooms;
    }
    int rate = ota * 100 > total * m->terms.share_boundary ? m->terms.ota_tier : m->terms.ota_base;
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
        int cost = compensation(m, gross * 100 / arrivals, walks);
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
                desk->tail_bound[0][r][n][free][0] = 0;
                for (int volume = 1; volume < TAIL_MAX; ++volume) {
                    upper = max(upper, value_by_volume[volume] - max(0, volume - free) * minimum_walk_cost);
                    desk->tail_bound[0][r][n][free][volume] = upper;
                }
            }
        }
    }
    /* T-1 demand uses the current rival price. The next response has no selling window. */
    memcpy(desk->tail_bound[1], desk->tail_bound[0], sizeof(desk->tail_bound[0]));
}

static int bound(const Desk *desk, const Batch batches[WINDOWS], const int occupied[NIGHTS], int max_cap) {
    const Market *m = &desk->m;
    int rate = min(m->terms.ota_base, m->terms.ota_tier);
    int total = batch_value(m, &batches[0], rate) + batch_value(m, &batches[1], rate);
    int r = batches[1].rival, war = batches[1].war;
    for (int n = 0; n < NIGHTS; ++n) {
        int free = m->capacity[n] - batches[0].arrivals[n] - batches[1].arrivals[n];
        int limit = max(0, m->capacity[n] + max_cap - occupied[n]);
        total += desk->tail_bound[war][r][n][max(0, free)][limit];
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

static int search(Desk *desk, int mode, const Action *fixed, Action best[WINDOWS]) {
    const Market *m = &desk->m;
    int value = INT_MIN, initial = rival_index(m, m->rival), empty[NIGHTS] = {0};
    Batch b[WINDOWS];
    if (mode == GREEDY) {
        int rival = initial, war = 0;
        for (int w = 0; w < WINDOWS; ++w) {
            int occupied[NIGHTS], best_round = INT_MIN;
            Batch selected = {0};
            occupancy(b, w, occupied);
            for (int d = TIERS - 1; d >= 0; --d) for (int o = TIERS - 1; o >= 0; --o) {
                for (int k = 0; k < CAPS; ++k) {
                    Action a = {d, o, cap_at(mode, k)};
                    b[w] = register_batch(desk, w, rival, war, occupied, a);
                    int candidate = settle(m, b, w + 1, NULL);
                    if (candidate > best_round) { best_round = candidate; selected = b[w]; }
                }
            }
            b[w] = selected;
            best[w] = selected.action;
            rival = selected.rival;
            war = selected.war;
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
            b[0] = register_batch(desk, 0, initial, 0, empty, a0);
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
                    b[1] = register_batch(desk, 1, b[0].rival, b[0].war, before_mid, a1);
                    seen_mid[k1] = b[1];
                    duplicate = 0;
                    for (int j = 0; j < k1; ++j) duplicate |= same_admissions(&b[1], &seen_mid[j]);
                    if (duplicate) continue;
                    int before_late[NIGHTS];
                    occupancy(b, 2, before_late);
                    if (bound(desk, b, before_late, max_cap) <= value) continue;
                    Prefix prefix = combine(m, &b[0], &b[1]);
                    for (int d2 = TIERS - 1; d2 >= 0; --d2) for (int o2 = TIERS - 1; o2 >= 0; --o2) {
                        for (int k2 = 0; k2 < caps(mode); ++k2) {
                            Action a2 = {d2, o2, cap_at(mode, k2)};
                            int net = terminal(desk, &prefix, b[1].rival, before_late, a2);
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
        m->static_rival < RIVAL_DYNAMIC || m->static_rival > RIVAL_MEMORYLESS ||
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
    int occupied[NIGHTS], rival = rival_index(&desk->m, desk->m.rival), war = 0;
    for (int w = 0; w < length; ++w) {
        occupancy(batches, w, occupied);
        batches[w] = register_batch(desk, w, rival, war, occupied, plan[w]);
        rival = batches[w].rival;
        war = batches[w].war;
    }
}

static void print_plan(const Action plan[WINDOWS]) {
    for (int w = 0; w < WINDOWS; ++w) printf(" %d %d %d", plan[w].direct, plan[w].ota, plan[w].cap);
}

int main(int argc, char **argv) {
    if (argc != 2) return EXIT_FAILURE;
    int jobs;
    if (scanf("%d", &jobs) != 1 || jobs < 1) return EXIT_FAILURE;
    int evaluate = strcmp(argv[1], "evaluate") == 0;
    int locked = strcmp(argv[1], "optimize_fixed") == 0;
    if (!evaluate && !locked && strcmp(argv[1], "optimize") != 0) return EXIT_FAILURE;
    Desk *desk = calloc(1, sizeof(*desk));
    if (desk == NULL) return EXIT_FAILURE;
    for (int job = 0; job < jobs; ++job) {
        if (!read_market(&desk->m)) return EXIT_FAILURE;
        prepare(desk);
        if (evaluate) {
            int length;
            Action actions[WINDOWS];
            Batch batches[WINDOWS];
            Line lines[WINDOWS];
            if (scanf("%d", &length) != 1 || length < 0 || length > WINDOWS) return EXIT_FAILURE;
            for (int w = 0; w < length; ++w)
                if (!read_action(&actions[w])) return EXIT_FAILURE;
            register_plan(desk, actions, length, batches);
            settle(&desk->m, batches, length, lines);
            for (int w = 0; w < length; ++w) {
                Action a = actions[w];
                Line line = lines[w];
                printf("%d %d %d %d %d %d %d %d %d %d %d\n", desk->m.price[a.direct],
                       desk->m.price[a.ota], a.cap, rival_price(&desk->m, batches[w].rival),
                       line.room_nights, line.cancelled, line.walks, line.gross, line.fee, line.walk_cost, line.net);
            }
        } else {
            int mode, has_fixed = 0;
            Action fixed, best[WINDOWS];
            if (scanf("%d", &mode) != 1 || mode < ALL_CAPS || mode > GREEDY) return EXIT_FAILURE;
            if (locked && (scanf("%d", &has_fixed) != 1 || has_fixed < 0 || has_fixed > 1)) return EXIT_FAILURE;
            if (has_fixed && (!read_action(&fixed) || mode == GREEDY ||
                              (mode == ZERO_CAP && fixed.cap != 0) || (mode == HIGH_CAP && fixed.cap != 6)))
                return EXIT_FAILURE;
            if (mode != GREEDY) prepare_tail_bound(desk);
            printf("%d", search(desk, mode, has_fixed ? &fixed : NULL, best));
            print_plan(best);
            putchar('\n');
        }
    }
    free(desk);
    return EXIT_SUCCESS;
}
