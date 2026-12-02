#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define COMPONENTS 6
#define LINES 3
#define SUPPLIERS 4

typedef long long Money;

static int integer(void) {
    int value;
    if (scanf("%d", &value) != 1) exit(2);
    return value;
}

static int rounded_ratio(int base, int numerator, int denominator) {
    return (base * numerator + denominator / 2) / denominator;
}

static void market(void) {
    const int next = integer();
    const int quote_count = integer();
    const int contraction = integer();
    const int slip = integer();
    const int spot_percent = integer();
    const int spot_days = integer();
    int surge[SUPPLIERS];
    for (int s = 0; s < SUPPLIERS; ++s) {
        int volume = integer();
        int threshold = integer();
        int percentage = integer();
        surge[s] = volume > threshold ? percentage : 0;
    }
    printf("[");
    for (int i = 0; i < quote_count; ++i) {
        int price = integer();
        int cap = integer();
        int lead = integer();
        int supplier = integer();
        int tight = integer();
        int hold = integer();
        int drift_steps = hold ? (next > 2 ? next - 2 : 0) : next - 1;
        price = rounded_ratio(price, 100 + 3 * drift_steps, 100);
        if (tight && next >= 3) {
            price = rounded_ratio(price, 100 + spot_percent, 100);
            lead += spot_days;
        }
        if (surge[supplier]) {
            price = rounded_ratio(price, 100 + surge[supplier], 100);
            cap = cap * (100 - contraction) / 100;
            lead += slip;
        }
        printf("%s[%d,%d,%d]", i ? "," : "", price, cap, lead + next - 1);
    }
    puts("]");
}

static int good_units(int gross, double yield, int target) {
    int good = (int)floor(gross * yield + 1e-9);
    return good < target ? good : target;
}

static double curve_yield(const int *knots, int pri, int alt) {
    double position = pri + alt ? 4.0 * alt / (pri + alt) : 0;
    int left = (int)position;
    if (left == 4) return knots[4] / 1000.0;
    return (knots[left] + (position - left) * (knots[left + 1] - knots[left])) / 1000.0;
}

static void settle(void) {
    const int crit = integer();
    const int pwr = integer();
    const int net = integer();
    int pri[COMPONENTS], alt[COMPONENTS], total[COMPONENTS];
    double component_yield[COMPONENTS];
    int above[COMPONENTS];
    for (int c = 0; c < COMPONENTS; ++c) {
        int knots[5];
        pri[c] = integer();
        alt[c] = integer();
        total[c] = pri[c] + alt[c];
        for (int k = 0; k < 5; ++k) knots[k] = integer();
        component_yield[c] = curve_yield(knots, pri[c], alt[c]);
        above[c] = total[c] > 0 && 1000 * alt[c] >= crit * total[c];
    }
    int bom[LINES][COMPONENTS], target[LINES], req[LINES];
    int scrap_fee[LINES], stop_fee[LINES], short_fee[LINES];
    double yields[LINES];
    int full = 1;
    for (int l = 0; l < LINES; ++l) {
        target[l] = integer();
        scrap_fee[l] = integer();
        stop_fee[l] = integer();
        short_fee[l] = integer();
        yields[l] = 1;
        for (int c = 0; c < COMPONENTS; ++c) {
            bom[l][c] = integer();
            if (bom[l][c]) yields[l] *= component_yield[c];
        }
        if (l != 2 && above[1] && above[5]) yields[l] *= 1 - pwr / 1000.0;
        if (l != 0 && above[3] && above[4]) yields[l] *= 1 - net / 1000.0;
        req[l] = (int)ceil((target[l] - 1e-9) / yields[l]);
    }
    for (int c = 0; c < COMPONENTS; ++c) {
        if (bom[0][c] * req[0] + bom[1][c] * req[1] + bom[2][c] * req[2] > total[c]) full = 0;
    }

    int best[LINES] = {req[0], req[1], req[2]};
    if (!full) {
        Money best_cost = -1;
        int best_good = -1;
        /* Visit the lexicographically greatest allocations first for the last tie-break. */
        for (int g1 = req[0]; g1 >= 0; --g1) {
            for (int g2 = req[1]; g2 >= 0; --g2) {
                int upper = req[2];
                for (int c = 0; c < COMPONENTS && upper >= 0; ++c) {
                    int residual = total[c] - bom[0][c] * g1 - bom[1][c] * g2;
                    if (residual < 0) upper = -1;
                    else if (bom[2][c] && residual / bom[2][c] < upper) upper = residual / bom[2][c];
                }
                for (int g3 = upper; g3 >= 0; --g3) {
                    int gross[LINES] = {g1, g2, g3};
                    Money cost = 0;
                    int good_total = 0;
                    for (int l = 0; l < LINES; ++l) {
                        int good = good_units(gross[l], yields[l], target[l]);
                        int shortfall = target[l] - good;
                        good_total += good;
                        cost += (Money)(gross[l] - good) * scrap_fee[l];
                        if (shortfall) cost += stop_fee[l] + (Money)shortfall * short_fee[l];
                    }
                    if (best_cost < 0 || cost < best_cost || (cost == best_cost && good_total > best_good)) {
                        best_cost = cost;
                        best_good = good_total;
                        memcpy(best, gross, sizeof(best));
                    }
                }
            }
        }
    }
    Money scrap_cost = 0, stop_cost = 0;
    printf("{\"lines\":[");
    for (int l = 0; l < LINES; ++l) {
        int good = good_units(best[l], yields[l], target[l]);
        int scrap = best[l] - good;
        int shortfall = target[l] - good;
        scrap_cost += (Money)scrap * scrap_fee[l];
        if (shortfall) stop_cost += stop_fee[l] + (Money)shortfall * short_fee[l];
        printf("%s{\"line_id\":\"SMT-%d\",\"target\":%d,\"yield\":%.12f,"
               "\"gross\":%d,\"good\":%d,\"scrap\":%d,\"shortfall\":%d}",
               l ? "," : "", l + 1, target[l], yields[l], best[l], good, scrap, shortfall);
    }

    int deadline = integer(), charter = integer(), per_unit = integer();
    int order_count = integer();
    Money purchase = 0, freight = 0, rebate = 0;
    int primary_units[SUPPLIERS] = {0};
    for (int i = 0; i < order_count; ++i) {
        int qty = integer(), price = integer(), lead = integer(), supplier = integer();
        int primary = integer();
        purchase += (Money)qty * price;
        if (qty && lead > deadline) freight += charter + (Money)qty * per_unit;
        if (primary) primary_units[supplier] += qty;
    }
    for (int s = 0; s < SUPPLIERS; ++s) {
        int threshold = integer(), amount = integer();
        if (primary_units[s] >= threshold) rebate += amount;
    }
    printf("],\"purchase_cents\":%lld,\"expedite_freight_cents\":%lld,"
           "\"scrap_disposal_cents\":%lld,\"stoppage_penalty_cents\":%lld,"
           "\"rebate_cents\":%lld,\"total_cents\":%lld}\n",
           purchase, freight, scrap_cost, stop_cost, rebate, purchase + freight + scrap_cost + stop_cost - rebate);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (strcmp(argv[1], "market") == 0) market();
    else if (strcmp(argv[1], "settle") == 0) settle();
    else return 2;
    return 0;
}
