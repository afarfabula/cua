/* stdin and backfill stdout: 48 slots in quarter/channel/slot order.
   0 = open, 1..10 = direct, 11 = house/PSA, 101..110 = AUTO-RTB. */
#include <stdio.h>
#include <string.h>

enum { SLOTS = 48, BRANDS = 10 };
static const double audience[4][3][4] = {
    {{1.44,1.36,1.22,1.42}, {1.02,1.13,.91,1.08}, {.88,.79,.93,.86}},
    {{1.45,.48,1.20,1.48}, {1.17,1.02,1.16,1.18}, {.91,1.33,.85,1.03}},
    {{1.26,1.15,1.27,1.56}, {1.11,.34,1.15,1.23}, {.87,1.12,.94,.91}},
    {{1.60,1.53,1.35,1.78}, {1.27,1.21,1.11,1.60}, {1.00,.96,1.18,1.08}}
};
static const double rate[] = {0,145,132,142,128,139,125,136,124,133,122};
/* Beverage, Auto, Finance, Sportswear, Tech */
static const double affinity[3][5] = {
    {.95,1.18,1.18,.86,1.00}, {.85,1.22,1.00,.95,1.20}, {1.24,.92,.80,1.22,1.02}
};
/* Reach in tenths makes the 4.2 boundary exact. */
static const int weight[] = {15,10,8};

static int brand(int code) { return code >= 101 ? code - 100 : code; }
static int category(int code) {
    int b = brand(code);
    return b >= 1 && b <= BRANDS ? (b - 1) / 2 : -1;
}

static void backfill(int a[SLOTS]) {
    for (int i = 0; i < SLOTS; i++) {
        if (a[i] != 0) continue;
        int q = i / 12, c = (i % 12) / 4, s = i % 4;
        int preferred = (q + c + s) % 5, alternate = (preferred + 1) % 5;
        /* Compare shortlisted categories in this channel and slot over prior quarters. */
        int scarcity[5] = {0};
        for (int j = i % 12; j < q * 12; j += 12) {
            int cat = category(a[j]);
            if (cat >= 0) scarcity[cat]++;
        }
        int winner = scarcity[preferred] <= scarcity[alternate] ? preferred : alternate;
        a[i] = 101 + 2 * winner + (q + c + s / 2) % 2;
    }
    for (int i = 0; i < SLOTS; i++) printf("%d%c", a[i], i == SLOTS - 1 ? '\n' : ' ');
}

static void evaluate(const int a[SLOTS], int tape) {
    int reach[BRANDS + 1] = {0}, aired[4][3][BRANDS + 1] = {{{0}}};
    int collisions = 0, fatigue = 0, first = 1;
    double gross = 0, penalty = 0, exposure[BRANDS + 1] = {0};
    if (tape) printf("{\"airings\":[");
    for (int i = 0; i < SLOTS; i++) {
        int q = i / 12, c = (i % 12) / 4, s = i % 4;
        int b = brand(a[i]), cat = category(a[i]);
        if (cat < 0) continue;
        reach[b] += weight[c];
        int frequency = reach[b] > 42;
        int repeat = q > 0 && aired[q - 1][c][b];
        aired[q][c][b] = 1;
        double imp = audience[q][c][s] * (frequency ? .72 : 1) * (repeat ? .85 : 1);
        double revenue = imp * rate[b] * affinity[c][cat] * (a[i] >= 101 ? .55 : 1);
        int clashes = 0;
        /* Count each adjacency or simultaneous pair once, including across quarter boundaries. */
        if (s > 0 || q > 0) clashes += category(a[i - (s > 0 ? 1 : 9)]) == cat;
        for (int d = 0; d < c; d++) clashes += category(a[q * 12 + d * 4 + s]) == cat;
        double charge = clashes * 140 + frequency * 110 + repeat * 65;
        gross += revenue;
        exposure[b] += imp;
        collisions += clashes;
        fatigue += frequency + repeat;
        penalty += charge;
        /* History includes per-airing observations from the same calculation as settlement. */
        if (tape) {
            printf("%s{\"quarter\":%d,\"channel\":%d,\"slot\":%d,\"creative\":\"CREATIVE-%03d\","
                   "\"source\":\"%s\",\"effective_exposure\":%.6f,\"gross_cny\":%.6f,"
                   "\"deduction_cny\":%.6f}", first ? "" : ",", q + 1, c, s + 1, b,
                   a[i] >= 101 ? "AUTO-RTB" : "DRAFT", imp, revenue, charge);
            first = 0;
        }
    }
    if (tape) printf("],\"settlement\":");
    printf("{\"gross\":%.6f,\"collisions\":%d,\"fatigue\":%d,\"penalty\":%.6f,"
           "\"net\":%.6f,\"exposure\":[", gross, collisions, fatigue, penalty, gross - penalty);
    for (int b = 1; b <= BRANDS; b++) printf("%.6f%c", exposure[b], b == BRANDS ? ']' : ',');
    printf(tape ? "}}\n" : "}\n");
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    int fill = !strcmp(argv[1], "backfill"), tape = !strcmp(argv[1], "tape");
    if (!fill && !tape && strcmp(argv[1], "evaluate")) return 2;
    int a[SLOTS];
    for (int i = 0; i < SLOTS; i++) {
        if (scanf("%d", &a[i]) != 1 || a[i] < 0 || (a[i] > 11 && (a[i] < 101 || a[i] > 110)))
            return 3;
    }
    if (fill) backfill(a);
    else evaluate(a, tape);
    return 0;
}
