#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { CHANNELS = 4, BUCKETS = 12, GUARDS = 4, REGIMES = 6 };
enum { MICRO, APAC, GIFT, SUB };
enum { CARD_TEST, FLOOD, EVASION, SPLIT_WAVE, STABLE, BLITZ };
enum { VELOCITY = 1, SPLIT = 2, DEVICE = 4, TOKEN = 8 };

typedef struct {
    int legitimate[BUCKETS], fraud[BUCKETS];
    int64_t margin, churn, chargeback_loss, issuer_dispute_fee, review_cost;
    int reject_rate, review_catch;
    int catch_rate[GUARDS], friction[GUARDS];
    int double_friction, renewal_cliff, synergy, bypass, base_friction, wave_split;
    int micro_token_relief;
} Channel;

typedef struct { int block, floor, flags; } Policy;

typedef struct {
    int legit[BUCKETS], fraud[BUCKETS];
    int legit_total, fraud_total, legit_blocked, fraud_blocked, legit_grey, fraud_grey;
    int legit_served, fraud_served, legit_rejected, fraud_caught;
    int abandoned, caught, bypassed, completed, lost, escaped, overflow;
    int64_t review_cost, yield;
} Result;

static const int scores[BUCKETS] = {0, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90};
static Channel channels[CHANNELS];
static int additions[REGIMES][CHANNELS][BUCKETS];
static int slices[4], capacities[4];

static void fail(const char *message)
{
    fprintf(stderr, "FRAUD4: %s\n", message);
    exit(EXIT_FAILURE);
}

static int bounded(int low, int high)
{
    int value;
    if (scanf("%d", &value) != 1 || value < low || value > high)
        fail("invalid integer in request");
    return value;
}

static int64_t cents(void)
{
    int64_t value;
    if (scanf("%" SCNd64, &value) != 1 || value < 0 || value > INT64_C(100000000))
        fail("invalid unit economics");
    return value;
}

static void configure(void)
{
    char version[16];
    if (scanf("%15s", version) != 1 || (strcmp(version, "F4") && strcmp(version, "F4V2")))
        fail("invalid protocol version");
    int has_token_relief = strcmp(version, "F4V2") == 0;

    for (int s = 0; s < 4; ++s) {
        slices[s] = bounded(1, 100);
        capacities[s] = bounded(1, 100000);
    }
    for (int i = 0; i < CHANNELS; ++i) {
        Channel *c = &channels[i];
        for (int b = 0; b < BUCKETS; ++b) c->legitimate[b] = bounded(0, 100000);
        for (int b = 0; b < BUCKETS; ++b) c->fraud[b] = bounded(0, 100000);
        c->margin = cents();
        c->churn = cents();
        c->chargeback_loss = cents();
        c->issuer_dispute_fee = cents();
        c->review_cost = cents();
        c->reject_rate = bounded(0, 1000);
        c->review_catch = bounded(0, 1000);
        for (int g = 0; g < GUARDS; ++g) c->catch_rate[g] = bounded(0, 1000);
        for (int g = 0; g < GUARDS; ++g) c->friction[g] = bounded(-1000, 1000);
        c->double_friction = bounded(0, 1000);
        c->renewal_cliff = bounded(0, 1000);
        c->synergy = bounded(0, 1000);
        c->bypass = bounded(0, 1000);
        c->base_friction = bounded(0, 1000);
        c->wave_split = bounded(0, 1000);
        if (has_token_relief) c->micro_token_relief = bounded(0, 1000);
    }
    for (int r = 1; r < REGIMES; ++r)
        for (int c = 0; c < CHANNELS; ++c)
            for (int b = 0; b < BUCKETS; ++b)
                additions[r][c][b] = bounded(0, 100000);
}

static Policy read_policy(void)
{
    Policy p;
    p.block = bounded(55, 95);
    p.floor = bounded(40, p.block);
    p.flags = bounded(0, 15);
    if (p.block % 5 || p.floor % 5) fail("invalid score increment");
    return p;
}

static int scaled(int count, int rate)
{
    return (int)(((int64_t)count * rate + 500) / 1000);
}

static int within(int value, int maximum)
{
    if (value < 0) return 0;
    if (value > maximum) return maximum;
    return value;
}

static void traffic(int stage, int regime, int i, Result *r)
{
    for (int b = 0; b < BUCKETS; ++b) {
        r->legit[b] = scaled(channels[i].legitimate[b], slices[stage] * 10);
        r->fraud[b] = scaled(channels[i].fraud[b] + additions[regime][i][b],
                             slices[stage] * 10);
        r->legit_total += r->legit[b];
        r->fraud_total += r->fraud[b];
    }
}

static void route(Policy p, int score, int legitimate, int fraud, Result *r)
{
    if (score >= p.block) {
        r->legit_blocked += legitimate;
        r->fraud_blocked += fraud;
    } else if (score >= p.floor) {
        r->legit_grey += legitimate;
        r->fraud_grey += fraud;
    }
}

static void score_orders(Policy p, Result *r)
{
    for (int b = 0; b < BUCKETS - 1; ++b)
        route(p, scores[b], r->legit[b], r->fraud[b], r);
    /* The published 90–100 bucket has equal subcohorts at scores 90 and 95. */
    int legit_95 = r->legit[BUCKETS - 1] / 2;
    int fraud_95 = r->fraud[BUCKETS - 1] / 2;
    route(p, 90, r->legit[BUCKETS - 1] - legit_95, r->fraud[BUCKETS - 1] - fraud_95, r);
    route(p, 95, legit_95, fraud_95, r);
}

static void serve_queue(Result results[], int depth, int capacity)
{
    int served[CHANNELS * 2], remainder[CHANNELS * 2], requested[CHANNELS * 2];
    int left = depth < capacity ? depth : capacity;
    int slots = left;
    for (int i = 0; i < CHANNELS; ++i) {
        requested[2 * i] = results[i].legit_grey;
        requested[2 * i + 1] = results[i].fraud_grey;
    }
    for (int j = 0; j < CHANNELS * 2; ++j) {
        int64_t share = (int64_t)requested[j] * slots;
        served[j] = depth ? (int)(share / depth) : 0;
        remainder[j] = depth ? (int)(share % depth) : 0;
        left -= served[j];
    }
    while (left > 0) {
        int best = 0;
        for (int j = 1; j < CHANNELS * 2; ++j)
            if (remainder[j] > remainder[best]) best = j;
        ++served[best];
        remainder[best] = -1;
        --left;
    }
    for (int i = 0; i < CHANNELS; ++i) {
        Result *r = &results[i];
        r->legit_served = served[i * 2];
        r->fraud_served = served[i * 2 + 1];
        r->overflow = r->legit_grey + r->fraud_grey - r->legit_served - r->fraud_served;
    }
}

static int split_regime(int regime)
{
    return regime == SPLIT_WAVE || regime == STABLE || regime == BLITZ;
}

static void settle(int i, int regime, int flags, Result *r)
{
    const Channel *c = &channels[i];
    int catch_rate = 0;
    int friction = c->base_friction;
    for (int g = 0; g < GUARDS; ++g) {
        if (flags & (1 << g)) {
            catch_rate += c->catch_rate[g];
            friction += c->friction[g];
        }
    }
    if (i == APAC && (flags & (VELOCITY | DEVICE)) == (VELOCITY | DEVICE))
        friction += c->double_friction;
    if (i == MICRO && (flags & (VELOCITY | TOKEN)) == (VELOCITY | TOKEN))
        friction -= c->micro_token_relief;
    if (split_regime(regime) && (flags & SPLIT)) {
        catch_rate += c->wave_split;
        if (i == GIFT && (flags & (VELOCITY | SPLIT | DEVICE)) == (VELOCITY | SPLIT | DEVICE))
            catch_rate += c->synergy;
    }

    r->legit_rejected = scaled(r->legit_served, c->reject_rate);
    r->fraud_caught = scaled(r->fraud_served, c->review_catch);
    int ready = r->legit_total - r->legit_blocked - r->legit_grey
                + r->legit_served - r->legit_rejected;
    /* Unserved suspected fraud times out without the benefit of human review. */
    int pending = r->fraud_total - r->fraud_blocked - r->fraud_caught;
    r->abandoned = scaled(ready, within(friction, 1000));
    if (i == SUB && (flags & DEVICE)) {
        int challenged = scaled(ready, c->renewal_cliff);
        r->abandoned = within(r->abandoned + scaled(challenged, c->renewal_cliff), ready);
    }
    r->caught = scaled(pending, within(catch_rate, 1000));
    if (i == GIFT && (flags & TOKEN))
        r->bypassed = scaled(r->fraud_total - pending + r->caught, c->bypass);

    r->completed = ready - r->abandoned;
    r->lost = r->legit_total - r->completed;
    r->escaped = pending - r->caught + r->bypassed;
    r->review_cost = (r->legit_grey + r->fraud_grey) * c->review_cost;
    r->yield = r->completed * c->margin - r->lost * c->churn
               - r->escaped * (c->chargeback_loss + c->issuer_dispute_fee) - r->review_cost;
}

static int next_regime(int stage, int regime, const Policy p[], int overflow)
{
    if (stage == 0) {
        if (p[MICRO].block > 75 || !(p[MICRO].flags & VELOCITY)) return FLOOD;
        if (p[GIFT].block <= 65 && (p[GIFT].flags & SPLIT)) return EVASION;
        return SPLIT_WAVE;
    }
    if (stage == 1) {
        if (regime == SPLIT_WAVE && !overflow && (p[GIFT].flags & SPLIT) && (p[SUB].flags & SPLIT))
            return STABLE;
        return BLITZ;
    }
    return regime;
}

static void print_buckets(const Result *r)
{
    for (int b = 0; b < BUCKETS; ++b) printf("%d ", r->legit[b]);
    for (int b = 0; b < BUCKETS; ++b) printf("%d ", r->fraud[b]);
}

static void calculate(int stage, int regime)
{
    Policy p[CHANNELS];
    Result r[CHANNELS] = {0};
    int depth = 0;
    int capacity = capacities[stage];
    for (int i = 0; i < CHANNELS; ++i) {
        p[i] = read_policy();
        traffic(stage, regime, i, &r[i]);
        score_orders(p[i], &r[i]);
        depth += r[i].legit_grey + r[i].fraud_grey;
    }
    serve_queue(r, depth, capacity);
    int overflow = depth > capacity ? depth - capacity : 0;
    int knee = capacity * 85 / 100;
    int soft = within(depth, capacity) - knee;
    if (soft < 0) soft = 0;
    int64_t drag = INT64_C(40) * soft * soft;
    int64_t timeout_loss = INT64_C(3100) * overflow + INT64_C(4) * overflow * overflow;
    int64_t total = -drag - timeout_loss, review = 0;
    for (int i = 0; i < CHANNELS; ++i) {
        settle(i, regime, p[i].flags, &r[i]);
        total += r[i].yield;
        review += r[i].review_cost;
    }
    printf("%d %d %d %d %" PRId64 " %" PRId64 " %" PRId64 " %" PRId64 "\n",
           next_regime(stage, regime, p, overflow), depth, capacity, overflow,
           review, drag, timeout_loss, total);
    for (int i = 0; i < CHANNELS; ++i) {
        const Result *c = &r[i];
        print_buckets(c);
        printf("%d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %" PRId64 " %" PRId64 "\n",
               c->legit_total, c->fraud_total, c->legit_blocked, c->fraud_blocked,
               c->legit_grey, c->fraud_grey, c->legit_served, c->fraud_served,
               c->legit_rejected, c->fraud_caught, c->abandoned, c->caught, c->bypassed,
               c->completed, c->lost, c->escaped, c->review_cost, c->yield);
    }
}

int main(void)
{
    char command;
    configure();
    while (scanf(" %c", &command) == 1) {
        int stage = bounded(0, 3);
        int regime = bounded(0, REGIMES - 1);
        if (command == 'E') {
            calculate(stage, regime);
        } else if (command == 'W') {
            for (int i = 0; i < CHANNELS; ++i) {
                Result r = {0};
                traffic(stage, regime, i, &r);
                print_buckets(&r);
                putchar('\n');
            }
        } else {
            fail("unknown operation");
        }
    }
    return ferror(stdin) || fflush(stdout) == EOF ? EXIT_FAILURE : EXIT_SUCCESS;
}
