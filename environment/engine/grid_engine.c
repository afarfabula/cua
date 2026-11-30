#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { SLOTS = 96, WINDOWS = 4, SLOTS_PER_WINDOW = 24 };

enum Kind { OBJECT, ARRAY, STRING, NUMBER, BOOLEAN, NIL };
typedef struct {
    enum Kind kind;
    const char *start;
    const char *end;
    int next;
    int size;
    double number;
} Token;

static char input[131072];
static Token tokens[8192];
static int token_count;
static const char *cursor;

static void fail(const char *message) {
    fprintf(stderr, "%s\n", message);
    exit(EXIT_FAILURE);
}

static void whitespace(void) {
    while (*cursor && strchr(" \t\r\n", *cursor)) cursor++;
}

static void digits(void) {
    if (!isdigit((unsigned char)*cursor)) fail("Expected digit");
    while (isdigit((unsigned char)*cursor)) cursor++;
}

static double parse_number(void) {
    const char *start = cursor;
    char *end;
    if (*cursor == '-') cursor++;
    if (*cursor == '0') cursor++;
    else digits();
    if (*cursor == '.') {
        cursor++;
        digits();
    }
    if (*cursor == 'e' || *cursor == 'E') {
        cursor++;
        if (*cursor == '+' || *cursor == '-') cursor++;
        digits();
    }
    double value = strtod(start, &end);
    if (end != cursor || !isfinite(value)) fail("Invalid number");
    return value;
}

static void parse_string(void) {
    cursor++;
    while (*cursor != '"') {
        if ((unsigned char)*cursor < 32) fail("Unterminated or invalid string");
        if (*cursor++ != '\\') continue;
        if (*cursor == 'u') {
            cursor++;
            for (int i = 0; i < 4; i++) {
                if (!isxdigit((unsigned char)*cursor)) fail("Invalid Unicode escape");
                cursor++;
            }
        } else {
            if (!*cursor || !strchr("\"\\/bfnrt", *cursor)) fail("Invalid escape");
            cursor++;
        }
    }
    cursor++;
}

static int parse_value(int depth) {
    whitespace();
    if (depth > 32 || token_count == (int)(sizeof tokens / sizeof *tokens))
        fail("JSON exceeds parser limits");

    int index = token_count++;
    Token *t = &tokens[index];
    t->start = cursor;
    switch (*cursor) {
        case '{':
        case '[': {
            char end = *cursor == '{' ? '}' : ']';
            t->kind = end == '}' ? OBJECT : ARRAY;
            cursor++;
            whitespace();
            if (*cursor != end) {
                for (;;) {
                    if (t->kind == OBJECT) {
                        if (*cursor != '"') fail("Expected object key");
                        parse_value(depth + 1);
                        whitespace();
                        if (*cursor != ':') fail("Expected colon");
                        cursor++;
                    }
                    parse_value(depth + 1);
                    t->size++;
                    whitespace();
                    if (*cursor == end) break;
                    if (*cursor != ',') fail("Expected comma");
                    cursor++;
                    whitespace();
                }
            }
            cursor++;
            break;
        }
        case '"':
            t->kind = STRING;
            parse_string();
            break;
        case 't':
        case 'f':
        case 'n': {
            const char *word = *cursor == 't' ? "true" : *cursor == 'f' ? "false" : "null";
            size_t length = strlen(word);
            if (strncmp(cursor, word, length)) fail("Invalid literal");
            t->kind = *cursor == 'n' ? NIL : BOOLEAN;
            t->number = *cursor == 't';
            cursor += length;
            break;
        }
        default:
            t->kind = NUMBER;
            t->number = parse_number();
    }
    t->end = cursor;
    t->next = token_count;
    return index;
}

/* Protocol keys and enum values use unescaped ASCII. */
static int equals(int index, const char *value) {
    if (index < 0 || tokens[index].kind != STRING) return 0;
    const Token *t = &tokens[index];
    return (size_t)(t->end - t->start - 2) == strlen(value)
        && !memcmp(t->start + 1, value, strlen(value));
}

static int member(int index, const char *key) {
    if (index < 0 || tokens[index].kind != OBJECT) fail("Expected object");
    int result = -1;
    for (int i = index + 1; i < tokens[index].next; i = tokens[i + 1].next) {
        if (equals(i, key)) {
            if (result >= 0) fail("Duplicate protocol key");
            result = i + 1;
        }
    }
    return result;
}

static double number(int object, const char *key) {
    int i = member(object, key);
    if (i < 0 || tokens[i].kind != NUMBER || fabs(tokens[i].number) > 1e9) fail(key);
    return tokens[i].number;
}

static double nonnegative(int object, const char *key) {
    double value = number(object, key);
    if (value < 0.0) fail(key);
    return value;
}

static int count_field(int object, const char *key) {
    double value = nonnegative(object, key);
    if (value > 3 || floor(value) != value) fail(key);
    return (int)value;
}

static int array(int object, const char *key, int min, int max) {
    int i = member(object, key);
    if (i < 0 || tokens[i].kind != ARRAY || tokens[i].size < min || tokens[i].size > max)
        fail(key);
    return i;
}

static const char *window_names[] = {"W1", "W2", "W3", "W4"};
static const double spot_ref[] = {350.0, 680.0, 445.0, 1020.0};
static const double dt = 0.25;
static const double demand_cap = 14.5;

static int window_index(int object) {
    int field = member(object, "window");
    for (int w = 0; w < WINDOWS; w++) {
        if (equals(field, window_names[w])) return w;
    }
    fail("Unknown window");
    return -1;
}

static const double net_mw[SLOTS] = {
     7.8,  8.0,  8.2,  8.0,
     7.7,  7.9,  8.1,  8.3,
     7.9,  8.1,  8.2,  7.8,
     7.7,  7.8,  8.2,  8.3,
     7.7,  7.9,  8.1,  8.3,
     7.6,  7.8,  8.2,  8.4,
     7.6,  7.9,  8.1,  8.4,
     9.3,  9.8, 10.2, 10.7,
    10.9, 11.3, 11.7, 12.1,
    10.4, 10.8, 11.9, 16.9,
    17.6, 10.0, 10.0, 10.4,
    11.6, 11.8, 12.2, 12.4,
     8.1,  8.4,  8.6,  8.9,
    10.8, 15.7, 10.9, 10.6,
     6.2,  6.4,  6.8,  7.0,
     6.9,  7.0,  7.3,  7.4,
     8.8,  9.3,  9.9, 10.0,
     9.7, 10.1, 10.4, 10.8,
    13.4, 13.9, 14.2, 14.5,
    14.2, 19.5, 14.4, 14.3,
    13.0, 13.0, 18.9, 11.9,
    12.6, 13.0, 13.4, 13.8,
    10.9, 11.2, 11.8, 12.1,
     9.0,  9.3,  9.7, 10.0,
};

static const double pv_mw[SLOTS] = {
    [28] = 0.2, 0.4, 0.6, 0.8,
    1.2, 1.4, 1.6, 1.8,
    2.2, 2.4, 2.6, 2.8,
    3.2, 3.4, 3.6, 3.8,
    3.8, 4.0, 4.0, 4.2,
    4.8, 5.0, 5.2, 5.0,
    4.9, 0.6, 5.0, 4.9,
    4.4, 4.1, 3.8, 3.5,
    2.3, 2.0, 1.8, 1.5,
    0.95, 0.90, 0.75, 0.60,
    0.60, 0.55, 0.45, 0.40,
};

static double efficiency(double power) {
    return fmax(0.70, 0.94 - 0.08 * fmax(0.0, fabs(power) - 5.5));
}

typedef struct { double depth; double price; } Tier;
typedef struct { Tier grid[3]; Tier green[2]; } Orderbook;
typedef struct { double quantity; double price; double cost; } Fill;

static long long ticks(double value) { return llround(value * 100.0); }

static Orderbook orderbook(int w, int aggression) {
    static const Orderbook books[WINDOWS] = {
        {{{35.50, 310}, {25, 345}, {25, 390}}, {{14, 365}, {8, 410}}},
        {{{30, 610}, {18, 675}, {24, 760}}, {{8, 710}, {5, 820}}},
        {{{29, 400}, {7, 445}, {6, 510}}, {{17, 425}, {10, 475}}},
        {{{35, 880}, {25, 980}, {95, 1120}}, {{10, 1040}, {8, 1180}}}
    };
    Orderbook book = books[w];
    if (w >= 2) {
        double price = 1.0 + 0.14 * aggression;
        double depth = 1.0 - 0.20 * aggression;
        for (int i = 0; i < 3; i++) book.grid[i].price = ticks(book.grid[i].price * price) / 100.0;
        for (int i = 0; i < 2; i++) book.green[i].price = ticks(book.green[i].price * price) / 100.0;
        book.grid[0].depth = ticks(book.grid[0].depth * depth) / 100.0;
        book.green[0].depth = ticks(book.green[0].depth * depth) / 100.0;
    }
    return book;
}

static void print_tiers(const Tier *tiers, int length) {
    putchar('[');
    for (int i = 0; i < length; i++)
        printf("%s{\"mwh\":%.17g,\"ask_cny\":%.17g}", i ? "," : "", tiers[i].depth, tiers[i].price);
    putchar(']');
}

static void get_orderbook(int root) {
    int w = window_index(root);
    int aggression = count_field(root, "aggression_count");
    Orderbook book = orderbook(w, aggression);
    printf("{\"window\":\"%s\",\"grid\":", window_names[w]);
    print_tiers(book.grid, 3);
    printf(",\"green\":");
    print_tiers(book.green, 2);
    printf(",\"spot_ref\":%.17g}\n", spot_ref[w]);
}

static Fill fill(const Tier *tiers, int length, double requested, double limit, int pay_as_ask) {
    Fill result = {0};
    for (int i = 0; i < length && result.quantity < requested; i++) {
        if (tiers[i].price > limit + 1e-6) break;
        double remaining = requested - result.quantity;
        if (pay_as_ask) result.cost += fmin(remaining, tiers[i].depth) * tiers[i].price;
        result.quantity = remaining <= tiers[i].depth ? requested : result.quantity + tiers[i].depth;
        result.price = tiers[i].price;
    }
    if (pay_as_ask) result.price = result.quantity > 0 ? result.cost / result.quantity : 0;
    else result.cost = result.quantity * result.price;
    return result;
}

static int history_aggression(int history, int length) {
    if (tokens[history].size != length) fail("Unexpected clearing history length");
    int total = 0;
    int row = history + 1;
    for (int w = 0; w < length; w++, row = tokens[row].next) {
        if (window_index(row) != w) fail("Unexpected clearing history order");
        int delta = count_field(row, "rival_aggression_delta");
        if (delta > 1 || (w >= 2 && delta)) fail("Invalid aggression delta");
        total += delta;
        if (total != count_field(row, "aggression_count_after")) fail("Invalid aggression history");
    }
    return total;
}

static void clear_window(int root) {
    int w = window_index(root);
    int aggression = history_aggression(array(root, "history", 0, WINDOWS - 1), w);
    int bid = member(root, "bid");
    Orderbook book = orderbook(w, aggression);
    double grid = nonnegative(bid, "grid_mwh");
    double green = nonnegative(bid, "green_mwh");
    double grid_limit = nonnegative(bid, "grid_limit_cny");
    double green_limit = nonnegative(bid, "green_limit_cny");
    Fill grid_fill = fill(book.grid, 3, grid, grid_limit, w == 3);
    Fill green_fill = fill(book.green, 2, green, green_limit, w == 3);
    double total = grid_fill.quantity + green_fill.quantity;
    long long total_ticks = ticks(total);
    int delta = (w == 0 && total_ticks >= 5900 && ticks(green_limit) >= 41000)
             || (w == 1 && total_ticks >= 5800 && ticks(grid_limit) >= 76000);
    printf("{\"window\":\"%s\",\"cleared_grid_mwh\":%.17g,\"grid_clearing_price\":%.17g,"
           "\"cleared_green_mwh\":%.17g,\"green_clearing_price\":%.17g,"
           "\"total_cleared_mwh\":%.17g,\"trade_cost_cny\":%.17g,"
           "\"rival_aggression_delta\":%d,\"aggression_count_after\":%d,\"advisory\":\"%s\"}\n",
           window_names[w], grid_fill.quantity, grid_fill.price, green_fill.quantity, green_fill.price,
           total, grid_fill.cost + green_fill.cost,
           delta, aggression + delta, delta ? "流动性预期趋紧，请留意后续盘口。" : "已记录本场出清。");
}

static const char *boolean(int value) { return value ? "true" : "false"; }

static void print_values(const double *values, int length) {
    putchar('[');
    for (int i = 0; i < length; i++) printf("%s%.17g", i ? "," : "", values[i]);
    putchar(']');
}

static void evaluate_day(int root) {
    int dispatch = array(root, "dispatch_slots", SLOTS, SLOTS);
    int sessions = array(root, "cleared_sessions", 0, WINDOWS);
    int aggression = history_aggression(sessions, tokens[sessions].size);
    int ledger = member(root, "ledger_ok");
    if (ledger < 0 || tokens[ledger].kind != BOOLEAN) fail("ledger_ok");
    int soc_ok = 1, power_ok = 1, bus_ok = 1;
    double soc[SLOTS + 1] = {7.0}, imports[WINDOWS] = {0}, peak = 0, degradation = 0;
    double prev_p = 0, ramp_prev = 0, ramp_power = 0;
    int ramp_slot = -1;
    int row = dispatch + 1;
    for (int s = 0; s < SLOTS; s++, row = tokens[row].next) {
        double p = number(row, "power_mw");
        double eta = efficiency(p);
        double excess = fmax(0.0, fabs(p) - 5.5);
        double grid = fmax(0.0, net_mw[s] + p);
        if (ramp_slot < 0 && fabs(p - prev_p) > 2.5 + 1e-6) {
            ramp_slot = s;
            ramp_prev = prev_p;
            ramp_power = p;
        }
        prev_p = p;
        degradation += dt * 1800.0 * excess * excess;
        soc[s + 1] = soc[s] + dt * (p >= 0 ? p * eta : p / eta);
        soc_ok &= soc[s + 1] >= 2.0 - 1e-6 && soc[s + 1] <= 19.0 + 1e-6;
        power_ok &= fabs(p) <= 8.0 + 1e-6;
        bus_ok &= number(row, "bus0_mw") == 4.0;
        imports[s / SLOTS_PER_WINDOW] += grid * dt;
        peak = fmax(peak, grid);
    }

    double green = 0, trades = 0, imbalance = 0, rebate = 0;
    double shortfall[WINDOWS] = {0}, surplus[WINDOWS] = {0};
    row = sessions + 1;
    for (int w = 0; w < WINDOWS; w++) {
        double bought = 0;
        if (w < tokens[sessions].size) {
            double green_fill = nonnegative(row, "cleared_green_mwh");
            bought = nonnegative(row, "cleared_grid_mwh") + green_fill;
            green += green_fill;
            trades += nonnegative(row, "trade_cost_cny");
            row = tokens[row].next;
        }
        shortfall[w] = fmax(0.0, imports[w] - bought);
        surplus[w] = fmax(0.0, bought - imports[w]);
        imbalance += shortfall[w] * 2.25 * spot_ref[w];
        rebate += surplus[w] * 0.35 * spot_ref[w];
    }
    double effective_green = green + 28.0;
    double green_ratio = 100.0 * effective_green / 274.0;
    int green_ok = green_ratio >= 35.0 - 1e-6;
    int ratchet = peak > demand_cap + 1e-6;
    double green_penalty = green_ok ? 0 : 18000.0 + 1200.0 * (0.35 * 274.0 - effective_green);
    double demand = ratchet ? 14000.0 + 6500.0 * (peak - demand_cap) : 0;
    double energy = trades + imbalance - rebate;

    printf("{\"soc_ok\":%s,\"power_limit_ok\":%s,\"ramp_ok\":%s,\"bus0_ok\":%s,\"end_soc_ok\":%s,"
           "\"ledger_ok\":%s,\"peak_15m_mw\":%.17g,\"ratchet_triggered\":%s,"
           "\"demand_ratchet_cny\":%.17g,\"battery_deg_cny\":%.17g,\"energy_cost_cny\":%.17g,"
           "\"trade_cost_cny\":%.17g,\"imbalance_penalty_cny\":%.17g,\"surplus_rebate_cny\":%.17g,"
           "\"green_penalty_cny\":%.17g,\"total_effective_cost_cny\":%.17g,"
           "\"green_ratio_pct\":%.17g,\"green_ok\":%s,\"cleared_green_mwh\":%.17g,"
           "\"effective_green_mwh\":%.17g,\"aggression_total\":%d,\"high_aggression\":%s,",
           boolean(soc_ok), boolean(power_ok), boolean(ramp_slot < 0), boolean(bus_ok), boolean(soc[SLOTS] >= 6.0 - 1e-6),
           boolean(tokens[ledger].number != 0), peak, boolean(ratchet), demand, degradation, energy,
           trades, imbalance, rebate, green_penalty, energy + demand + degradation + green_penalty,
           green_ratio, boolean(green_ok), green, effective_green, aggression, boolean(aggression >= 2));
    printf("\"window_imports\":");
    print_values(imports, WINDOWS);
    printf(",\"window_shortfalls\":");
    print_values(shortfall, WINDOWS);
    printf(",\"window_surpluses\":");
    print_values(surplus, WINDOWS);
    printf(",\"soc_trace\":");
    print_values(soc, SLOTS + 1);
    printf(",\"first_ramp_violation\":");
    if (ramp_slot < 0) printf("null");
    else printf("{\"slot\":%d,\"prev_power_mw\":%.17g,\"power_mw\":%.17g,\"delta_mw\":%.17g}",
                ramp_slot, ramp_prev, ramp_power, fabs(ramp_power - ramp_prev));
    puts("}");
}

static void get_profile(void) {
    printf("{\"profile\":[");
    for (int s = 0; s < SLOTS; s++)
        printf("%s[%.17g,%.17g]", s ? "," : "", net_mw[s], pv_mw[s]);
    printf("],\"efficiency\":[");
    for (int i = 0; i <= 80; i++)
        printf("%s%.17g", i ? "," : "", efficiency(i / 10.0));
    puts("]}");
}

int main(void) {
    size_t length = fread(input, 1, sizeof input - 1, stdin);
    if (ferror(stdin) || (length == sizeof input - 1 && fgetc(stdin) != EOF)
        || memchr(input, '\0', length)) fail("Invalid or oversized input");
    input[length] = '\0';
    cursor = input;
    int root = parse_value(0);
    whitespace();
    if (*cursor) fail("Unexpected trailing input");
    int mode = member(root, "mode");
    if (equals(mode, "clear_window")) clear_window(root);
    else if (equals(mode, "get_orderbook")) get_orderbook(root);
    else if (equals(mode, "evaluate_day")) evaluate_day(root);
    else if (equals(mode, "get_profile")) get_profile();
    else fail("Unsupported mode");
    return EXIT_SUCCESS;
}
