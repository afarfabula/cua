#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define INIT 1393926167u
#define RIVAL_BUDGET 180
#define EDGE_COUNT 31
#define BLOCK_COUNT 12
#define MAX_OPEN 18
#define UNIT 5
#define OUR 1
#define RIVAL 0
#define UNLIMITED (-1)
#define UNKNOWN INT16_MIN
#define LIMIT 10000

enum { EXACT, LOWER, UPPER };

static const int VALUES[BLOCK_COUNT] = {60, 45, 40, 45, 55, 65, 65, 65, 60, 60, 65, 60};
static const int DEPOSITS[EDGE_COUNT] = {35, 45, 20, 25, 20, 45, 25, 40, 25, 15, 20, 30, 35, 30, 25, 25, 30, 40, 15, 40, 25, 30, 30, 45, 40, 35, 20, 35, 30, 15, 20};
static unsigned full, affordable[RIVAL_BUDGET / UNIT + 2];
static int open_count, edges[MAX_OPEN], costs[MAX_OPEN];
static unsigned needed[MAX_OPEN][2];
static int revenues[MAX_OPEN][2];
static unsigned captures_at[1u << MAX_OPEN];
static int16_t *memo[2], *profit;

static uint32_t box_mask(int b)
{
    int r = b / 4, c = b % 4;
    return (1u << (r*4+c)) | (1u << ((r+1)*4+c)) |
           (1u << (16+r*5+c)) | (1u << (17+r*5+c));
}

static int prepare(uint32_t mask, const int values[], const int deposits[], int budget, int want_profit)
{
    open_count = 0;
    for (int e = 0; e < EDGE_COUNT; ++e) {
        if (mask & (1u << e))
            continue;
        if (open_count == MAX_OPEN)
            return 0;
        edges[open_count] = e;
        costs[open_count++] = deposits[e] / UNIT;
    }
    full = (1u << open_count) - 1;
    for (int left = 0; left <= budget; ++left) {
        affordable[left] = 0;
        for (int j = 0; j < open_count; ++j)
            if (costs[j] <= left)
                affordable[left] |= 1u << j;
    }
    memset(needed, 0, sizeof needed);
    memset(revenues, 0, sizeof revenues);
    memset(captures_at, 0, (full + 1) * sizeof(*captures_at));
    for (int b = 0; b < BLOCK_COUNT; ++b) {
        uint32_t box = box_mask(b);
        unsigned bits = 0;
        for (int j = 0; j < open_count; ++j)
            if (box & (1u << edges[j]))
                bits |= 1u << j;
        for (unsigned rest = bits; rest; rest &= rest - 1) {
            int j = __builtin_ctz(rest);
            int side = revenues[j][0] != 0;
            needed[j][side] = bits ^ (1u << j);
            revenues[j][side] = values[b] / UNIT;
            unsigned free_bits = full ^ bits;
            for (unsigned subset = free_bits;; subset = (subset - 1) & free_bits) {
                captures_at[needed[j][side] | subset] |= 1u << j;
                if (!subset)
                    break;
            }
        }
    }
    size_t size = (full + 1) * (budget == UNLIMITED ? 1 : budget + 1);
    memo[OUR] = malloc(size * sizeof(int16_t));
    memo[RIVAL] = malloc(size * sizeof(int16_t));
    profit = want_profit ? malloc(size * sizeof(int16_t)) : NULL;
    if (!memo[OUR] || !memo[RIVAL] || (want_profit && !profit)) {
        free(memo[OUR]);
        free(memo[RIVAL]);
        free(profit);
        return 0;
    }
    for (size_t i = 0; i < size; ++i) {
        memo[OUR][i] = memo[RIVAL][i] = UNKNOWN;
        if (want_profit)
            profit[i] = UNKNOWN;
    }
    return 1;
}

static void release(void)
{
    free(memo[OUR]);
    free(memo[RIVAL]);
    free(profit);
}

static int gain(unsigned s, int j)
{
    return ((s & needed[j][0]) == needed[j][0] ? revenues[j][0] : 0) +
           ((s & needed[j][1]) == needed[j][1] ? revenues[j][1] : 0);
}

static unsigned options(unsigned s, int left)
{
    return (full ^ s) & (left == UNLIMITED ? full : affordable[left]);
}

static int spend(int left, int j)
{
    return left == UNLIMITED ? UNLIMITED : left - costs[j];
}

static size_t key(unsigned s, int left)
{
    return s + (full + 1) * (left == UNLIMITED ? 0 : left);
}

/* Combined future net profit is fixed at each mask. Minimizing OUR minus
   RIVAL therefore maximizes RIVAL's future net profit, and vice versa. */
static int solve_relative(unsigned s, int left, int turn, int alpha, int beta)
{
    unsigned eligible = options(s, left);
    if (!eligible)
        return 0;  /* No future RIVAL claims are possible. */
    int16_t *cached = &memo[turn][key(s, left)];
    int original_alpha = alpha, original_beta = beta;
    if (*cached != UNKNOWN) {
        int kind = (uint16_t)*cached & 3;
        int value = (*cached - kind) / 4;
        if (kind == EXACT || (kind == LOWER && value >= beta) || (kind == UPPER && value <= alpha))
            return value;
        if (kind == LOWER && value > alpha)
            alpha = value;
        if (kind == UPPER && value < beta)
            beta = value;
    }
    int best = turn == OUR ? LIMIT : -LIMIT;
    unsigned rest = turn == OUR ? full ^ s : eligible;
    unsigned captures = captures_at[s] & rest;
    while (rest) {
        int j = __builtin_ctz(captures ? captures : rest);
        unsigned bit = 1u << j;
        unsigned next = s | bit;
        if (turn == OUR) {
            int q = solve_relative(next, left, captures ? OUR : RIVAL, alpha, beta);
            if (q < best)
                best = q;
            if (best < beta)
                beta = best;
        } else {
            int margin = gain(s, j) - costs[j];
            int q = margin + solve_relative(next, spend(left, j), captures ? RIVAL : OUR,
                                            alpha - margin, beta - margin);
            if (q > best)
                best = q;
            if (best > alpha)
                alpha = best;
        }
        if (alpha >= beta)
            break;
        rest ^= bit;
        captures &= ~bit;
    }
    // Two low bits encode the bound type. Custom boards are limited to keep scores in range.
    *cached = best * 4 + (best <= original_alpha ? UPPER : best >= original_beta ? LOWER : EXACT);
    return best;
}

static int rival_choice(unsigned s, int left)
{
    int best = solve_relative(s, left, RIVAL, -LIMIT, LIMIT);
    for (unsigned rest = options(s, left); rest; rest &= rest - 1) {
        int j = __builtin_ctz(rest);
        int capture = gain(s, j);
        int target = best - capture + costs[j];
        int q = solve_relative(s | (1u << j), spend(left, j), capture ? RIVAL : OUR, target - 1, target);
        if (q >= target)
            return j;
    }
    return -1;
}

static unsigned after_rival(unsigned s, int *left)
{
    for (int j; (j = rival_choice(s, *left)) >= 0;) {
        int capture = gain(s, j);
        s |= 1u << j;
        *left = spend(*left, j);
        if (!capture)
            break;
    }
    return s;
}

static int solve_profit(unsigned s, int left);

static int profit_choice(unsigned s, int left, int j)
{
    int capture = gain(s, j);
    unsigned next = s | (1u << j);
    if (!capture)
        next = after_rival(next, &left);
    return capture - costs[j] + solve_profit(next, left);
}

static int solve_profit(unsigned s, int left)
{
    if (s == full)
        return 0;
    int16_t *cached = &profit[key(s, left)];
    if (*cached != UNKNOWN)
        return *cached;
    if (!options(s, left)) {
        int total = 0;
        for (unsigned rest = full ^ s; rest; rest &= rest - 1) {
            int j = __builtin_ctz(rest);
            total += gain(s, j) - costs[j];
            s |= 1u << j;
        }
        return *cached = total;
    }
    int best = INT16_MIN;
    for (unsigned rest = full ^ s; rest; rest &= rest - 1) {
        int q = profit_choice(s, left, __builtin_ctz(rest));
        if (q > best)
            best = q;
    }
    return *cached = best;
}

static int our_choice(unsigned s, int left)
{
    int best = solve_profit(s, left);
    for (unsigned rest = full ^ s; rest; rest &= rest - 1) {
        int j = __builtin_ctz(rest);
        if (profit_choice(s, left, j) == best)
            return j;
    }
    return -1;
}

static int parse_list(const char *arg, int dest[], int size)
{
    for (int i = 0; i < size; ++i) {
        char *end;
        long value = strtol(arg, &end, 10);
        if (end == arg || value < UNIT || value > 2000 || value % UNIT
                || *end != (i+1 == size ? '\0' : ','))
            return 0;
        dest[i] = (int)value;
        arg = end + 1;
    }
    return 1;
}

int main(int argc, char **argv)
{
    if (argc != 4 && argc != 7)
        return 2;

    const char *mode = argv[1];
    char *end;
    unsigned long raw_mask = strtoul(argv[2], &end, 10);
    if (end == argv[2] || *end || raw_mask >= (1u << EDGE_COUNT))
        return 2;
    uint32_t mask = (uint32_t)raw_mask;
    long input = strtol(argv[3], &end, 10);
    if (end == argv[3] || *end)
        return 2;
    int values[BLOCK_COUNT], deposits[EDGE_COUNT], budget = RIVAL_BUDGET;
    memcpy(values, VALUES, sizeof values);
    memcpy(deposits, DEPOSITS, sizeof deposits);
    if (argc == 7) {
        long cap = strtol(argv[6], &end, 10);
        if (end == argv[6] || *end || cap < UNLIMITED || cap > RIVAL_BUDGET + UNIT
                || (cap != UNLIMITED && cap % UNIT)
                || !parse_list(argv[4], values, BLOCK_COUNT) || !parse_list(argv[5], deposits, EDGE_COUNT))
            return 2;
        budget = (int)cap;
    } else if ((mask & INIT) != INIT) {
        return 2;
    }

    if (!strcmp(mode, "gain")) {
        if (input < 0 || input >= EDGE_COUNT)
            return 2;
        int capture = 0;
        for (int b = 0; b < BLOCK_COUNT; ++b) {
            uint32_t box = box_mask(b);
            if ((mask & box) != box && ((mask | (1u << input)) & box) == box)
                capture += values[b];
        }
        printf("%d %d\n", capture, deposits[input]);
        return 0;
    }

    int best_mode = !strcmp(mode, "best");
    if ((!best_mode && strcmp(mode, "rival")) || input < 0 || input % UNIT
            || (budget != UNLIMITED && input > budget))
        return 2;
    int left = budget == UNLIMITED ? UNLIMITED : (budget - (int)input) / UNIT;
    if (!prepare(mask, values, deposits, left, best_mode))
        return 2;
    int j = best_mode ? our_choice(0, left) : rival_choice(0, left);
    printf("%d", j < 0 ? -1 : edges[j]);
    if (best_mode)
        printf(" %d", solve_profit(0, left) * UNIT);
    puts("");
    release();
    return 0;
}
