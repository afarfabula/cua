/* Deterministic Creator Week settlement. The service owns all persistence. */
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int64_t Number;

enum { A, B, C, D, E, BUCKETS };
enum { REPORT_REDLINE = 1, TRUST_REDLINE = 2, BUCKET_REDLINE = 4, HHI_REDLINE = 8 };

typedef struct {
    Number new_share, trust, fatigue[BUCKETS], seed_pool, regime;
} State;

typedef struct {
    Number clicks, engage, retention, report_penalty, imbalance, net;
    Number new_net, vet_net, report_rate, hhi, max_bucket;
    unsigned violations;
    State after;
} Day;

static const State initial = {3500, 8000, {0, 0, 0, 0, 0}, 400, 1};

static Number clamp(Number n, Number low, Number high)
{
    if (n < low) return low;
    if (n > high) return high;
    return n;
}

static Number excess(Number n, Number threshold)
{
    return n > threshold ? n - threshold : 0;
}

static Number square(Number n)
{
    return n * n;
}

static Day settle(State before, const Number w[BUCKETS])
{
    const Number a = w[A], b = w[B], c = w[C], d = w[D], e = w[E];
    const Number viral = before.regime == 2;
    const Number late = before.regime >= 3;
    const Number closing = before.regime == 4;
    const Number b_over = square(excess(b, 8));
    const Number d_over = square(excess(d, 16));
    const Number pipeline = before.seed_pool * a / 100;
    const Number viral_pipeline = viral * (excess(before.seed_pool, 1600) * a / 100
                                          + excess(before.new_share, 3500) / 2);
    Number squares = 0;
    Number load = 0;
    Day day = {0};

    for (int bucket = 0; bucket < BUCKETS; ++bucket) {
        squares += square(w[bucket]);
        load += before.fatigue[bucket] * w[bucket];
        if (w[bucket] > day.max_bucket) day.max_bucket = w[bucket];
        Number fatigue = before.fatigue[bucket] / 2 + 3 * square(w[bucket]);
        if (bucket == A) fatigue += 9 * square(excess(a, 28));
        if (bucket == D) fatigue += 10 * late * d_over;
        day.after.fatigue[bucket] = clamp(fatigue, 0, 10000);
    }
    load /= 150;
    day.clicks = 11700 - 6*a + 60*b - 16*c + 33*d;
    day.report_rate = 98 + 2*b + d + (1 + viral)*b_over + (1 + 2*late)*d_over
                      + b*d/10 + before.fatigue[D]/150 - e;
    day.engage = 2660 + a + 14*b - 5*c + 10*d + 18*clamp(d, 0, 16)
                 + 2*closing*(before.trust/25);
    day.imbalance = 300 + (squares - 1620)/2 + 6*square(excess(19, e)) + load;
    day.new_net = 3400 - 31*a - 57*b + 16*c + 8*d
                  + (2 + 5*late + 3*closing)*pipeline + 12*viral_pipeline
                  + 3*(before.new_share*(90+c-a)/1000) - 2*load - 2*day.report_rate;
    day.vet_net = 3600 + 6*a - 89*b - 37*c - 15*d
                  + (2 + 8*late + 4*closing)*pipeline + 13*viral_pipeline + 15*late*a
                  + 3*((10000-before.new_share)*(90+a-c)/1000) - 3*day.report_rate;
    day.report_penalty = 5 * day.report_rate;
    day.retention = day.new_net + day.vet_net + day.report_penalty;
    day.net = day.engage + day.retention - day.report_penalty - day.imbalance;
    day.hhi = (squares*10000 + 4050) / 8100;
    day.after.new_share = clamp(before.new_share - 160 - 13*a - 4*b + 19*c + 600*viral,
                                1000, 6500);
    day.after.seed_pool = clamp(before.seed_pool - 100 - (38 + 10*late)*a + (63 + 23*viral)*c,
                                0, 5000);
    day.after.trust = clamp(before.trust + 150 + 3*e - day.report_rate, 0, 10000);
    day.after.regime = clamp(before.regime + 1, 1, 4);
    if (day.report_rate > 380) day.violations |= REPORT_REDLINE;
    if (day.after.trust < 7000) day.violations |= TRUST_REDLINE;
    if (day.max_bucket > 45) day.violations |= BUCKET_REDLINE;
    if (squares > 2268) day.violations |= HHI_REDLINE;
    return day;
}

static void print_state(State state)
{
    printf("{\"new_share\":%" PRId64 ",\"trust\":%" PRId64 ",\"fatigue\":[",
           state.new_share, state.trust);
    for (int i = 0; i < BUCKETS; ++i) printf("%s%" PRId64, i ? "," : "", state.fatigue[i]);
    printf("],\"seed_pool\":%" PRId64 ",\"regime\":%" PRId64 "}", state.seed_pool, state.regime);
}

static void print_day(const Day *day, State before)
{
    printf("{\"t0_clicks\":%" PRId64 ",\"t1_breakdown\":{"
           "\"effective_engage\":%" PRId64 ",\"lag1_retention\":%" PRId64
           ",\"lag1_report_penalty\":%" PRId64 ",\"eco_imbalance_penalty\":%" PRId64
           ",\"net_value\":%" PRId64 ",\"new_cohort_net\":%" PRId64
           ",\"vet_cohort_net\":%" PRId64 ",\"report_rate_bp\":%" PRId64
           ",\"hhi_bp\":%" PRId64 ",\"max_bucket\":%" PRId64 "},\"redline_violations\":%u",
           day->clicks, day->engage, day->retention, day->report_penalty, day->imbalance,
           day->net, day->new_net, day->vet_net, day->report_rate, day->hhi, day->max_bucket,
           day->violations);
    printf(",\"state_before\":");
    print_state(before);
    printf(",\"state_after\":");
    print_state(day->after);
    putchar('}');
}

static int read_number(const char *text, Number *value, Number low, Number high)
{
    if (!*text || strspn(text, "0123456789") != strlen(text)) return 0;
    char *end;
    const intmax_t parsed = strtoimax(text, &end, 10);
    if (*end || parsed < low || parsed > high) return 0;
    *value = (Number)parsed;
    return 1;
}

static int read_action(char **args, Number weights[BUCKETS])
{
    Number sum = 0;
    for (int i = 0; i < BUCKETS; ++i) {
        if (!read_number(args[i], &weights[i], 0, 90)) return 0;
        sum += weights[i];
    }
    return sum == 90;
}

int main(int argc, char **argv)
{
    State state = initial;
    Number actions[4][BUCKETS];
    if (argc == 2 && strcmp(argv[1], "--initial") == 0) {
        print_state(initial);
        puts("");
        return 0;
    }
    if (argc == 16 && strcmp(argv[1], "--historical") == 0) {
        if (!read_number(argv[2], &state.new_share, 1000, 6500)
            || !read_number(argv[3], &state.trust, 0, 10000)
            || !read_number(argv[9], &state.seed_pool, 0, 5000)
            || !read_number(argv[10], &state.regime, 1, 4)) return 2;
        for (int i = 0; i < BUCKETS; ++i) {
            if (!read_number(argv[4+i], &state.fatigue[i], 0, 10000)) return 2;
        }
        if (!read_action(argv+11, actions[0])) return 2;
        const Day day = settle(state, actions[0]);
        print_day(&day, state);
        puts("");
        return 0;
    }
    const int days = (argc - 2) / BUCKETS;
    if (argc < 7 || (argc - 2) % BUCKETS || days > 4
        || (strcmp(argv[1], "--step") != 0
            && (strcmp(argv[1], "--replay") != 0 || days != 4))) {
        fputs("usage: recsys10_engine --step|--replay A B C D E [A B C D E ...]\n", stderr);
        return 2;
    }
    for (int i = 0; i < days; ++i) {
        if (!read_action(argv+2+i*BUCKETS, actions[i])) {
            fputs("invalid allocation\n", stderr);
            return 2;
        }
    }
    Number phase[2] = {0, 0}, new_total = 0, vet_total = 0;
    unsigned violations = 0;
    printf("{\"days\":[");
    for (int i = 0; i < days; ++i) {
        Day day = settle(state, actions[i]);
        if (i) putchar(',');
        print_day(&day, state);
        state = day.after;
        phase[i/2] += day.net;
        new_total += day.new_net;
        vet_total += day.vet_net;
        violations |= day.violations << (4*i);
    }
    printf("],\"phase12_net\":%" PRId64 ",\"phase34_net\":%" PRId64
           ",\"new_cohort_total\":%" PRId64 ",\"vet_cohort_total\":%" PRId64
           ",\"total_net_value\":%" PRId64 ",\"redline_violations\":%u}\n",
           phase[0], phase[1], new_total, vet_total, phase[0]+phase[1], violations);
    return 0;
}
