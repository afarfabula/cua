#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define COMPONENTS 6
#define LINES 3
#define SUPPLIERS 4
#define WINDOWS 4
#define MODULES 2

typedef long long Money;

static const char *const component_ids[] = {"C0", "C1", "C2", "C3", "C4", "C5"};
static const char *const line_ids[] = {"SMT-1", "SMT-2", "SMT-3"};
static const char *const supplier_ids[] = {"SUP-ALPHA", "SUP-BETA", "SUP-GAMMA", "SUP-DELTA"};
static const char *const module_ids[] = {"MOD-PWR", "MOD-NET"};
static const int thermal_pairs[MODULES][2] = {{1, 5}, {3, 4}};
static const int line_modules[LINES][MODULES] = {{1, 0}, {1, 1}, {0, 1}};

/* A token points into the original input so market can copy quote metadata verbatim. */
typedef struct {
    size_t start, end, after;
    char type;
} Token;

typedef struct {
    char *text;
    Token *tokens;
    size_t length, pos, count;
} Json;

static void invalid(const char *reason) {
    fprintf(stderr, "Invalid engine input: %s\n", reason);
    exit(2);
}

static void *allocate(void *memory, size_t size) {
    void *result = realloc(memory, size);
    if (!result) invalid("out of memory");
    return result;
}

static void whitespace(Json *json) {
    while (json->pos < json->length && strchr(" \t\r\n", json->text[json->pos])) ++json->pos;
}

static void parse_value(Json *json, unsigned depth) {
    whitespace(json);
    if (json->pos == json->length || depth > 64) invalid("malformed JSON");
    if (json->count % 256 == 0)
        json->tokens = allocate(json->tokens, (json->count + 256) * sizeof(*json->tokens));
    size_t id = json->count++;
    size_t start = json->pos;
    char type = json->text[json->pos++];
    if (type == '{' || type == '[') {
        char close = type == '{' ? '}' : ']';
        whitespace(json);
        if (json->text[json->pos] != close) {
            for (;;) {
                if (type == '{') {
                    if (json->text[json->pos] != '"') invalid("expected an object key");
                    parse_value(json, depth + 1);
                    whitespace(json);
                    if (json->text[json->pos++] != ':') invalid("expected a colon");
                }
                parse_value(json, depth + 1);
                whitespace(json);
                if (json->text[json->pos] == close) break;
                if (json->text[json->pos++] != ',') invalid("expected a comma");
                whitespace(json);
            }
        }
        ++json->pos;
    } else if (type == '"') {
        while (json->pos < json->length && json->text[json->pos] != '"') {
            if (json->text[json->pos++] == '\\') ++json->pos;
        }
        if (json->pos >= json->length) invalid("unterminated string");
        ++json->pos;
    } else {
        if (!strchr("-0123456789tfn", type)) invalid("expected a value");
        while (json->pos < json->length && !strchr(" ,]}\t\r\n", json->text[json->pos]))
            ++json->pos;
    }
    json->tokens[id] = (Token){start, json->pos, json->count, type};
}

static Json read_json(void) {
    Json json = {0};
    size_t capacity = 4096;
    json.text = allocate(NULL, capacity);
    int ch;
    while ((ch = getchar()) != EOF) {
        if (ch == 0) invalid("NUL byte");
        if (json.length + 1 == capacity) json.text = allocate(json.text, capacity *= 2);
        json.text[json.length++] = (char)ch;
    }
    json.text[json.length] = '\0';
    parse_value(&json, 0);
    whitespace(&json);
    if (json.pos != json.length || json.tokens[0].type != '{') invalid("expected one JSON object");
    return json;
}

static int key_is(const Json *json, size_t id, const char *key) {
    Token token = json->tokens[id];
    return token.type == '"' && token.end - token.start == strlen(key) + 2 &&
           memcmp(json->text + token.start + 1, key, strlen(key)) == 0;
}

static size_t find(const Json *json, size_t id, const char *key) {
    if (json->tokens[id].type != '{') invalid("expected an object");
    for (size_t i = id + 1; i < json->tokens[id].after; i = json->tokens[i + 1].after)
        if (key_is(json, i, key)) return i + 1;
    return 0;
}

static size_t field(const Json *json, size_t id, const char *key) {
    size_t result = find(json, id, key);
    if (!result) invalid(key);
    return result;
}

static size_t item(const Json *json, size_t id, int index) {
    if (json->tokens[id].type != '[') invalid("expected an array");
    size_t i = id + 1;
    while (index-- > 0 && i < json->tokens[id].after) i = json->tokens[i].after;
    if (i >= json->tokens[id].after) invalid("array is too short");
    return i;
}

static double number(const Json *json, size_t id) {
    Token token = json->tokens[id];
    const char *start = json->text + token.start;
    char *end;
    double value = strtod(start, &end);
    if (end == start || end != json->text + token.end || !isfinite(value))
        invalid("expected a number");
    return value;
}

static int integer(const Json *json, size_t id, int maximum) {
    double value = number(json, id);
    if (value < 0 || value > maximum || value != floor(value)) invalid("integer outside range");
    return (int)value;
}

static int member_int(const Json *json, size_t id, const char *key, int maximum) {
    return integer(json, field(json, id, key), maximum);
}

static int lookup(const Json *json, size_t id, const char *const *names, int length) {
    for (int i = 0; i < length; ++i)
        if (key_is(json, id, names[i])) return i;
    invalid("unknown identifier");
    return -1;
}

static Money price_cents(const Json *json, size_t quote) {
    double price = number(json, field(json, quote, "unit_price_cny"));
    if (price < 0 || price > INT_MAX / 100.0) invalid("unit price outside range");
    return (Money)round(price * 100);
}

static Money price_change(Money price, int percent) {
    return (price * (100 + percent) + 50) / 100;
}

static void print_token(const Json *json, size_t id) {
    Token token = json->tokens[id];
    fwrite(json->text + token.start, 1, token.end - token.start, stdout);
}

static void market(const Json *json) {
    int window = member_int(json, 0, "window", WINDOWS);
    if (window == 0) invalid("window must be 1 through 4");
    size_t rules = field(json, 0, "rules");
    int threshold = member_int(json, rules, "T_win", INT_MAX);
    int surge = member_int(json, rules, "surge_pct", 1000);
    int contraction = member_int(json, rules, "contraction_pct", 100);
    int slip = member_int(json, rules, "slip_days", 1000);
    int spot = integer(json, item(json, field(json, rules, "spot_pct"), window - 1), 1000);
    int spot_days = integer(json, item(json, field(json, rules, "spot_days"), window - 1), 1000);
    int tight[COMPONENTS] = {0};
    size_t group = field(json, rules, "tight");
    if (json->tokens[group].type != '[') invalid("tight must be an array");
    for (size_t i = group + 1; i < json->tokens[group].after; i = json->tokens[i].after)
        tight[lookup(json, i, component_ids, COMPONENTS)] = 1;

    int surged[SUPPLIERS] = {0};
    size_t volumes = field(json, 0, "volumes");
    for (int s = 0; s < SUPPLIERS; ++s) {
        size_t id = json->tokens[volumes].type == '[' ? item(json, volumes, s) :
                    find(json, volumes, supplier_ids[s]);
        if (id) surged[s] = integer(json, id, INT_MAX) > threshold;
    }

    size_t quotes = field(json, 0, "quotes");
    if (json->tokens[quotes].type != '[') invalid("quotes must be an array");
    putchar('[');
    for (size_t q = quotes + 1; q < json->tokens[quotes].after; q = json->tokens[q].after) {
        int s = lookup(json, field(json, q, "supplier_id"), supplier_ids, SUPPLIERS);
        int c = lookup(json, field(json, q, "component_id"), component_ids, COMPONENTS);
        Money price = price_change(price_cents(json, q), 3 * (window - 1));
        int cap = member_int(json, q, "window_cap", INT_MAX);
        int lead = member_int(json, q, "lead_time_days", 1000000) + window - 1;
        if (window >= 3 && tight[c]) {
            price = price_change(price, spot);
            lead += spot_days;
        }
        if (window > 1 && surged[s]) {
            price = price_change(price, surge);
            cap = (int)((Money)cap * (100 - contraction) / 100);
            lead += slip;
        }
        printf("%s{", q == quotes + 1 ? "" : ",");
        for (size_t k = q + 1; k < json->tokens[q].after; k = json->tokens[k + 1].after) {
            if (k != q + 1) putchar(',');
            print_token(json, k);
            putchar(':');
            if (key_is(json, k, "unit_price_cny")) printf("%lld.%02lld", price / 100, price % 100);
            else if (key_is(json, k, "window_cap")) printf("%d", cap);
            else if (key_is(json, k, "lead_time_days")) printf("%d", lead);
            else print_token(json, k + 1);
        }
        putchar('}');
    }
    puts("]");
}

typedef struct {
    int bom[LINES][COMPONENTS];
    int curves[COMPONENTS][3];
    int crit, deltas[MODULES];
} Process;

typedef struct {
    double nominal[LINES], measured[LINES], factors[MODULES];
} Yields;

static Process read_process(const Json *json) {
    Process process;
    size_t bom = field(json, 0, "bom");
    size_t curves = field(json, 0, "curves");
    size_t rules = field(json, 0, "rules");
    for (int l = 0; l < LINES; ++l)
        for (int c = 0; c < COMPONENTS; ++c)
            process.bom[l][c] = integer(json, item(json, item(json, bom, l), c), 1000);
    for (int c = 0; c < COMPONENTS; ++c)
        for (int k = 0; k < 3; ++k)
            process.curves[c][k] = integer(json, item(json, item(json, curves, c), k), 1000);
    process.crit = member_int(json, rules, "crit", 1000);
    process.deltas[0] = member_int(json, rules, "pwr", 1000);
    process.deltas[1] = member_int(json, rules, "net", 1000);
    return process;
}

static double curve_yield(const int knots[3], int alt, int total) {
    double position = total ? 2.0 * alt / total : 0;
    int left = position > 1 ? 1 : 0;
    return (knots[left] + (position - left) * (knots[left + 1] - knots[left])) / 1000;
}

static Yields calculate_yields(const Process *process, const int alt[], const int total[]) {
    Yields yields;
    double single[COMPONENTS];
    int above[COMPONENTS];
    for (int c = 0; c < COMPONENTS; ++c) {
        single[c] = curve_yield(process->curves[c], alt[c], total[c]);
        above[c] = total[c] > 0 && 1000LL * alt[c] >= (Money)process->crit * total[c];
    }
    for (int m = 0; m < MODULES; ++m) {
        const int *pair = thermal_pairs[m];
        int delta = above[pair[0]] && above[pair[1]] ? process->deltas[m] : 0;
        yields.factors[m] = (1000 - delta) / 1000.0;
    }
    for (int l = 0; l < LINES; ++l) {
        yields.nominal[l] = 1;
        for (int c = 0; c < COMPONENTS; ++c)
            if (process->bom[l][c]) yields.nominal[l] *= single[c];
        yields.measured[l] = yields.nominal[l];
        for (int m = 0; m < MODULES; ++m)
            if (line_modules[l][m]) yields.measured[l] *= yields.factors[m];
    }
    return yields;
}

static void print_yields(const double values[]) {
    putchar('{');
    for (int l = 0; l < LINES; ++l)
        printf("%s\"%s\":%.12f", l ? "," : "", line_ids[l], values[l]);
    putchar('}');
}

static void pilot(const Json *json) {
    Process process = read_process(json);
    int alt[COMPONENTS] = {0}, total[COMPONENTS];
    size_t ratios = field(json, 0, "ratios");
    for (int c = 0; c < COMPONENTS; ++c) {
        size_t value = c ? field(json, ratios, component_ids[c]) : find(json, ratios, component_ids[c]);
        if (value) alt[c] = integer(json, value, c ? 100 : 0);
        total[c] = 100;
    }
    Yields yields = calculate_yields(&process, alt, total);
    printf("{\"nominal_line_yields\":");
    print_yields(yields.nominal);
    printf(",\"measured_line_yields\":");
    print_yields(yields.measured);
    printf(",\"module_diagnostics\":[");
    for (int m = 0; m < MODULES; ++m)
        printf("%s{\"module\":\"%s\",\"status\":\"%s\",\"measured_factor\":%.3f}",
               m ? "," : "", module_ids[m], yields.factors[m] < 1 ? "THERMAL_DERATE" : "NOMINAL",
               yields.factors[m]);
    puts("]}");
}

typedef struct {
    int target, scrap_fee, stop_fee, short_fee;
} LineFees;

typedef struct {
    int gross, good;
    Money scrap, stoppage;
} Lot;

static Lot line_lot(int gross, double yield, LineFees fees) {
    int good = (int)floor(gross * yield + 1e-9);
    if (good > fees.target) good = fees.target;
    int shortage = fees.target - good;
    Money stoppage = shortage ? fees.stop_fee + (Money)shortage * fees.short_fee : 0;
    return (Lot){gross, good, (Money)(gross - good) * fees.scrap_fee, stoppage};
}

static void read_line_fees(const Json *json, size_t finance, LineFees fees[]) {
    size_t targets = field(json, 0, "targets");
    size_t scrap = field(json, finance, "scrap_cents");
    size_t stop = field(json, finance, "stop_cents");
    size_t shortage = field(json, finance, "short_cents");
    for (int l = 0; l < LINES; ++l)
        fees[l] = (LineFees){integer(json, item(json, targets, l), INT_MAX),
                             integer(json, item(json, scrap, l), INT_MAX),
                             integer(json, item(json, stop, l), INT_MAX),
                             integer(json, item(json, shortage, l), INT_MAX)};
}

static void optimize(const Process *process, const int total[], const Yields *yields,
                     const LineFees fees[], Lot best[]) {
    int upper[LINES] = {0};
    Lot independent[LINES];
    for (int l = 0; l < LINES; ++l) {
        int cap = INT_MAX;
        for (int c = 0; c < COMPONENTS; ++c) {
            int units = process->bom[l][c];
            if (units && total[c] / units < cap) cap = total[c] / units;
        }
        double yield = yields->measured[l];
        double needed = yield > 0 ? ceil((fees[l].target - 1e-9) / yield) : 0;
        upper[l] = needed < cap ? (int)needed : cap;
        independent[l] = line_lot(upper[l], yield, fees[l]);
        for (int g = upper[l] - 1; g >= 0; --g) {
            Lot lot = line_lot(g, yield, fees[l]);
            Money cost = lot.scrap + lot.stoppage;
            Money minimum = independent[l].scrap + independent[l].stoppage;
            if (cost < minimum || (cost == minimum && lot.good > independent[l].good))
                independent[l] = lot;
        }
    }

    int feasible = 1;
    for (int c = 0; c < COMPONENTS; ++c) {
        Money used = 0;
        for (int l = 0; l < LINES; ++l) used += (Money)process->bom[l][c] * independent[l].gross;
        if (used > total[c]) feasible = 0;
    }
    if (feasible) {
        memcpy(best, independent, LINES * sizeof(*best));
        return;
    }

    Money best_cost = LLONG_MAX, best_good = -1;
    /* Visit larger gross allocations first for the final lexicographic tie-break. */
    for (int g1 = upper[0]; g1 >= 0; --g1) {
        Lot a = line_lot(g1, yields->measured[0], fees[0]);
        for (int g2 = upper[1]; g2 >= 0; --g2) {
            int limit = upper[2];
            for (int c = 0; c < COMPONENTS && limit >= 0; ++c) {
                Money residual = total[c] - (Money)process->bom[0][c] * g1 -
                                 (Money)process->bom[1][c] * g2;
                int units = process->bom[2][c];
                if (residual < 0) limit = -1;
                else if (units && residual / units < limit) limit = (int)(residual / units);
            }
            if (limit < 0) continue;
            Lot b = line_lot(g2, yields->measured[1], fees[1]);
            for (int g3 = limit; g3 >= 0; --g3) {
                Lot c = line_lot(g3, yields->measured[2], fees[2]);
                Money cost = a.scrap + a.stoppage + b.scrap + b.stoppage + c.scrap + c.stoppage;
                Money good = (Money)a.good + b.good + c.good;
                if (cost < best_cost || (cost == best_cost && good > best_good)) {
                    best_cost = cost;
                    best_good = good;
                    best[0] = a;
                    best[1] = b;
                    best[2] = c;
                }
            }
        }
    }
}

static void settle(const Json *json) {
    Process process = read_process(json);
    size_t finance = field(json, 0, "finance");
    size_t orders = field(json, 0, "orders");
    if (json->tokens[orders].type != '[') invalid("orders must be an array");
    LineFees fees[LINES];
    read_line_fees(json, finance, fees);
    int deadline = member_int(json, finance, "cut_in_deadline_days", INT_MAX);
    int charter = member_int(json, finance, "charter_cents", INT_MAX);
    int per_unit = member_int(json, finance, "freight_unit_cents", INT_MAX);
    Money pilot_cost = (Money)member_int(json, 0, "pilot_count", INT_MAX) *
                       member_int(json, finance, "pilot_fee_cents", INT_MAX);
    int alt[COMPONENTS] = {0}, total[COMPONENTS] = {0};
    Money purchase = 0, freight = 0, scrap = 0, stoppage = 0;
    for (size_t q = orders + 1; q < json->tokens[orders].after; q = json->tokens[q].after) {
        int c = lookup(json, field(json, q, "component_id"), component_ids, COMPONENTS);
        size_t role = field(json, q, "role");
        int is_alt = key_is(json, role, "ALTERNATE");
        if (!is_alt && !key_is(json, role, "PRIMARY")) invalid("unknown quote role");
        int qty = member_int(json, q, "qty", INT_MAX - total[c]);
        if (!c && is_alt && qty) invalid("C0 requires primary supply");
        total[c] += qty;
        if (is_alt) alt[c] += qty;
        purchase += qty * price_cents(json, q);
        if (qty && member_int(json, q, "lead_time_days", INT_MAX) > deadline)
            freight += charter + (Money)qty * per_unit;
    }
    Yields yields = calculate_yields(&process, alt, total);
    Lot best[LINES];
    optimize(&process, total, &yields, fees, best);
    printf("{\"lines\":[");
    for (int l = 0; l < LINES; ++l) {
        Lot lot = best[l];
        scrap += lot.scrap;
        stoppage += lot.stoppage;
        printf("%s{\"line_id\":\"%s\",\"target\":%d,\"yield\":%.12f,\"gross\":%d,"
               "\"good\":%d,\"scrap\":%d,\"shortfall\":%d}",
               l ? "," : "", line_ids[l], fees[l].target, yields.measured[l],
               lot.gross, lot.good, lot.gross - lot.good, fees[l].target - lot.good);
    }
    printf("],\"purchase_cents\":%lld,\"freight_cents\":%lld,\"scrap_cents\":%lld,"
           "\"stoppage_cents\":%lld,\"pilot_cents\":%lld,\"total_cents\":%lld}\n",
           purchase, freight, scrap, stoppage, pilot_cost, purchase + freight + scrap + stoppage + pilot_cost);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    Json json = read_json();
    if (strcmp(argv[1], "market") == 0) market(&json);
    else if (strcmp(argv[1], "pilot") == 0) pilot(&json);
    else if (strcmp(argv[1], "settle") == 0) settle(&json);
    else invalid("unknown command");
    free(json.tokens);
    free(json.text);
    return 0;
}
