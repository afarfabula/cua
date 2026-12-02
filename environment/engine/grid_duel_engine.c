#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define INIT 420078876u
#define EDGE_COUNT 31
#define BLOCK_COUNT 12
#define MAX_OPEN 19
#define CAPACITY (1u << MAX_OPEN)
#define UNKNOWN INT_MIN
#define OUR 1
#define RIVAL 0

static const int VALUES[BLOCK_COUNT] = {260, 200, 210, 250, 130, 165, 150, 185, 200, 95, 210, 175};
static const int DEPOSITS[EDGE_COUNT] = {52, 49, 61, 54, 63, 67, 40, 40, 28, 23, 16, 16, 21, 33, 51, 34, 61, 63, 57, 29, 22, 42, 34, 17, 36, 24, 42, 30, 66, 16, 47};
static unsigned full;
static int open_count, edges[MAX_OPEN], costs[MAX_OPEN];
static unsigned needed[MAX_OPEN][2];
static int revenues[MAX_OPEN][2];
static int relative[2][CAPACITY], rival_move[CAPACITY], profit[CAPACITY], our_move[CAPACITY];

static uint32_t box_mask(int b)
{
    int r = b / 4, c = b % 4;
    return (1u << (r*4+c)) | (1u << ((r+1)*4+c)) |
           (1u << (16+r*5+c)) | (1u << (17+r*5+c));
}

static int prepare(uint32_t initial, const int values[], const int deposits[])
{
    open_count = 0;
    for (int e = 0; e < EDGE_COUNT; ++e) {
        if (initial & (1u << e))
            continue;
        if (open_count == MAX_OPEN)
            return 0;
        edges[open_count] = e;
        costs[open_count++] = deposits[e];
    }
    full = (1u << open_count) - 1;
    memset(revenues, 0, sizeof revenues);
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
            revenues[j][side] = values[b];
        }
    }
    for (unsigned s = 0; s < full; ++s)
        relative[OUR][s] = relative[RIVAL][s] = profit[s] = UNKNOWN;
    return 1;
}

static int gain(unsigned s, int j)
{
    return ((s & needed[j][0]) == needed[j][0] ? revenues[j][0] : 0) +
           ((s & needed[j][1]) == needed[j][1] ? revenues[j][1] : 0);
}

/* Net profit difference with claimant-paid deposits and capture priority. */
static int solve_relative(unsigned s, int turn)
{
    if (s == full)
        return 0;
    if (relative[turn][s] != UNKNOWN)
        return relative[turn][s];

    int best = turn == OUR ? INT_MIN : INT_MAX;
    int choice = -1;
    for (unsigned rest = full ^ s; rest; rest &= rest - 1) {
        int j = __builtin_ctz(rest);
        int capture = gain(s, j), net = capture - costs[j];
        int q = (turn == OUR ? net : -net) +
                solve_relative(s | (1u << j), capture ? turn : 1 - turn);
        if (turn == OUR ? q > best : q < best) {
            best = q;
            choice = j;
        }
    }
    if (turn == RIVAL)
        rival_move[s] = choice;
    return relative[turn][s] = best;
}

static unsigned after_rival(unsigned s)
{
    while (s != full) {
        solve_relative(s, RIVAL);
        int j = rival_move[s], capture = gain(s, j);
        s |= 1u << j;
        if (!capture)
            break;
    }
    return s;
}

/* OUR maximizes its own net profit given the fixed rival policy above. */
static int solve_profit(unsigned s)
{
    if (s == full)
        return 0;
    if (profit[s] != UNKNOWN)
        return profit[s];

    int best = INT_MIN;
    for (unsigned rest = full ^ s; rest; rest &= rest - 1) {
        int j = __builtin_ctz(rest), capture = gain(s, j);
        unsigned next = s | (1u << j);
        int q = capture - costs[j] + solve_profit(capture ? next : after_rival(next));
        if (q > best) {
            best = q;
            our_move[s] = j;
        }
    }
    return profit[s] = best;
}

static int parse_list(const char *arg, int dest[], int size)
{
    for (int i = 0; i < size; ++i) {
        char *end;
        long value = strtol(arg, &end, 10);
        if (end == arg || value < 0 || value > 10000 || *end != (i+1 == size ? '\0' : ','))
            return 0;
        dest[i] = (int)value;
        arg = end + 1;
    }
    return 1;
}

int main(int argc, char **argv)
{
    if (argc < 2)
        return 2;

    const char *mode = argv[1];
    uint32_t initial = INIT;
    uint32_t mask = argc > 2 ? (uint32_t)strtoul(argv[2], NULL, 10) : initial;
    int values[BLOCK_COUNT], deposits[EDGE_COUNT];
    memcpy(values, VALUES, sizeof values);
    memcpy(deposits, DEPOSITS, sizeof deposits);
    if (argc == 6) {
        initial = (uint32_t)strtoul(argv[3], NULL, 10);
        if (!parse_list(argv[4], values, BLOCK_COUNT) || !parse_list(argv[5], deposits, EDGE_COUNT))
            return 2;
    }
    if ((mask & initial) != initial || !prepare(initial, values, deposits))
        return 2;

    unsigned s = 0;
    for (int j = 0; j < open_count; ++j)
        if (mask & (1u << edges[j]))
            s |= 1u << j;

    if (!strcmp(mode, "rival")) {
        solve_relative(s, RIVAL);
        printf("%d\n", s == full ? -1 : edges[rival_move[s]]);
    } else if (!strcmp(mode, "best")) {
        int net = solve_profit(s);
        printf("%d %d\n", s == full ? -1 : edges[our_move[s]], net);
    } else if (!strcmp(mode, "gain") && argc == 4) {
        int e = atoi(argv[3]), capture = 0;
        if (e < 0 || e >= EDGE_COUNT)
            return 2;
        for (int b = 0; b < BLOCK_COUNT; ++b) {
            uint32_t box = box_mask(b);
            if ((mask & box) != box && ((mask | (1u << e)) & box) == box)
                capture += values[b];
        }
        printf("%d %d\n", capture, deposits[e]);
    } else {
        return 2;
    }
    return 0;
}
