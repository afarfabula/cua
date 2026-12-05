#include <ctype.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { DAYS = 3, NIGHTS = 2, GUESTS = 6, ATTRS = 5, ZONES = 4, MAX_ITEMS = 128, PAIRS = 4 };
enum { TRANSPORT, SPOT, RESTAURANT, HOTEL };
enum { RIDE, AM_SPOT, LUNCH, PM_SPOT, DINNER, LODGING, SLOTS };
enum { ACCESS = 1, BOAT = 2, SHELLFISH = 4, PORK_ALCOHOL = 8, NUTS = 16 };
enum { POLL_FATIGUE = 3, STRAIN_LIMIT = 16 };
static const int personal_redline[GUESTS] = {ACCESS, SHELLFISH, BOAT, PORK_ALCOHOL, NUTS, 0};

typedef struct {
    int kind, zone, redlines;
    int capacity[2][DAYS];
    int max_uses, open_slots, best_slot, cuisine, walk_load, attrs[ATTRS];
    int bridge_extra, stop_extra, motion_flag, wind_bridge_blocked;
} Item;

typedef struct {
    int weights[ATTRS], slot_bonus, cuisine_penalty;
    int fatigue_per_unit, bus_motion, hotel_change, walk_cap, walk_slope;
} Guest;

typedef struct {
    int first, second, bonus[GUESTS];
} Pair;

typedef struct {
    int wind, spa_zone, item_count, minutes_per_unit;
    int polls_used, rival_crowd_units[DAYS];
    int base[ZONES][ZONES], wind_extra[ZONES][ZONES];
    Guest guests[GUESTS];
    Item items[MAX_ITEMS + 1];
    Pair pairs[PAIRS];
    int days[DAYS][SLOTS];
    int rooms[NIGHTS][GUESTS];
} Input;

typedef struct {
    int access, boat, dietary;
    bool rooms_ok, open_ok;
    int pref[GUESTS], fatigue[GUESTS];
    int synergy_hits, clash_hits, fatigue_cliff_days, polls_used;
} Result;

static void bad_input(void)
{
    fputs("Invalid TRAVEL3 engine input\n", stderr);
    exit(2);
}

static bool read_token(char *token, size_t size)
{
    int c;
    size_t length = 0;
    do {
        c = getchar();
    } while (c != EOF && isspace(c));
    while (c != EOF && !isspace(c)) {
        if (c == '\0' || length + 1 >= size)
            bad_input();
        token[length++] = (char)c;
        c = getchar();
    }
    if (ferror(stdin))
        bad_input();
    token[length] = '\0';
    return length != 0;
}

static int read_int(int low, int high)
{
    char token[16], *end;
    long value;
    if (!read_token(token, sizeof token))
        bad_input();
    errno = 0;
    value = strtol(token, &end, 10);
    if (end == token || *end != '\0' || errno != 0 || value < low || value > high)
        bad_input();
    return (int)value;
}

static int read_minutes(int minutes_per_unit)
{
    int minutes = read_int(0, 1000);
    if (minutes % minutes_per_unit)
        bad_input();
    return minutes;
}

static void read_matrix(int matrix[ZONES][ZONES], int minutes_per_unit)
{
    for (int from = 0; from < ZONES; ++from)
        for (int to = 0; to < ZONES; ++to)
            matrix[from][to] = read_minutes(minutes_per_unit);
}

/* TRAVEL3 uses whitespace, with one-based booked-item and room guest IDs.
 * After the header and two minute matrices come six guest coefficient rows,
 * item rows (including slot bits and a cuisine code), four pair rows, three plan rows, and
 * two room rows. The serializer is environment/seed/init_db.py.
 */
static void read_input(Input *in)
{
    static const int slot_kind[SLOTS] = {TRANSPORT, SPOT, RESTAURANT, SPOT,
                                         RESTAURANT, HOTEL};
    char magic[9];
    if (!read_token(magic, sizeof magic) || strcmp(magic, "TRAVEL3") != 0)
        bad_input();
    in->wind = read_int(0, 1);
    in->spa_zone = read_int(0, ZONES - 1);
    in->item_count = read_int(1, MAX_ITEMS);
    in->minutes_per_unit = read_int(1, 1000);
    in->polls_used = read_int(0, 4);
    for (int d = 0; d < DAYS; ++d)
        in->rival_crowd_units[d] = read_int(0, 50);
    read_matrix(in->base, in->minutes_per_unit);
    read_matrix(in->wind_extra, in->minutes_per_unit);
    for (int g = 0; g < GUESTS; ++g) {
        Guest *guest = &in->guests[g];
        for (int a = 0; a < ATTRS; ++a)
            guest->weights[a] = read_int(0, 100);
        guest->slot_bonus = read_int(0, 1000);
        guest->cuisine_penalty = read_int(0, 1000);
        guest->fatigue_per_unit = read_int(0, 100);
        guest->bus_motion = read_int(0, 1000);
        guest->hotel_change = read_int(0, 1000);
        guest->walk_cap = read_int(0, 100);
        guest->walk_slope = read_int(0, 1000);
    }
    for (int i = 1; i <= in->item_count; ++i) {
        Item *item = &in->items[i];
        item->kind = read_int(TRANSPORT, HOTEL);
        item->zone = item->kind == TRANSPORT ? read_int(-1, -1) : read_int(0, ZONES - 1);
        item->redlines = read_int(0, ACCESS | BOAT | SHELLFISH | PORK_ALCOHOL | NUTS);
        for (int wind = 0; wind < 2; ++wind)
            for (int d = 0; d < DAYS; ++d)
                item->capacity[wind][d] = read_int(0, 1000);
        item->max_uses = read_int(1, DAYS);
        item->open_slots = read_int(0, (1 << SLOTS) - 1);
        item->best_slot = read_int(-1, SLOTS - 1);
        item->cuisine = read_int(0, MAX_ITEMS);
        item->walk_load = read_int(0, 100);
        item->bridge_extra = read_minutes(in->minutes_per_unit);
        item->stop_extra = read_minutes(in->minutes_per_unit);
        item->motion_flag = read_int(0, 1);
        item->wind_bridge_blocked = read_int(0, 1);
        for (int a = 0; a < ATTRS; ++a)
            item->attrs[a] = read_int(0, 100);
    }
    for (int p = 0; p < PAIRS; ++p) {
        Pair *pair = &in->pairs[p];
        pair->first = read_int(1, in->item_count);
        pair->second = read_int(1, in->item_count);
        if (pair->first == pair->second || in->items[pair->first].kind != SPOT
            || (in->items[pair->second].kind != SPOT && in->items[pair->second].kind != RESTAURANT))
            bad_input();
        for (int g = 0; g < GUESTS; ++g)
            pair->bonus[g] = read_int(0, 1000);
    }
    for (int d = 0; d < DAYS; ++d) {
        for (int s = 0; s < SLOTS; ++s) {
            int id = read_int(0, in->item_count);
            if (id && (in->items[id].kind != slot_kind[s] || (d == NIGHTS && s == LODGING)))
                bad_input();
            in->days[d][s] = id;
        }
    }
    for (int d = 0; d < NIGHTS; ++d)
        for (int g = 0; g < GUESTS; ++g)
            in->rooms[d][g] = read_int(0, GUESTS);
    if (read_token(magic, sizeof magic))
        bad_input();
}

static bool room_conflict(const int rooms[GUESTS])
{
    for (int i = 0; i < GUESTS; i += 2)
        if ((rooms[i] == 4 && rooms[i + 1] == 6) || (rooms[i] == 6 && rooms[i + 1] == 4))
            return true;
    return false;
}

static bool room_coverage(const int rooms[GUESTS])
{
    unsigned seen = 0;
    for (int i = 0; i < GUESTS; ++i)
        if (rooms[i])
            seen |= 1u << (rooms[i] - 1);
    return seen == (1u << GUESTS) - 1u;
}

static void add_item(const Input *in, const Item *item, int slot,
                     bool repeated, bool conflict, Result *out)
{
    int flags = item->redlines;
    out->access += (flags & ACCESS) != 0;
    out->boat += (flags & BOAT) != 0;
    out->dietary += ((flags & SHELLFISH) != 0) + ((flags & PORK_ALCOHOL) != 0)
                  + ((flags & NUTS) != 0);
    if (repeated)
        return;
    for (int g = 0; g < GUESTS; ++g) {
        if ((flags & personal_redline[g]) || (conflict && (g == 3 || g == 5)))
            continue;
        const Guest *guest = &in->guests[g];
        for (int a = 0; a < ATTRS; ++a)
            out->pref[g] += guest->weights[a] * item->attrs[a];
        if (slot == item->best_slot)
            out->pref[g] += guest->slot_bonus;
    }
}

typedef struct {
    int minutes, bridge_legs, walk_total;
} DayRoute;

static void add_leg(const Input *in, const Item *ride, int day, int from, int to,
                    DayRoute *route, Result *out)
{
    bool windy_day = day == 1 && in->wind;
    route->minutes += in->base[from][to] + (windy_day ? in->wind_extra[from][to] : 0);
    /* ZONE_C and ZONE_D occupy indices 2 and 3 in the transit matrix. */
    if (from != to && (from >= 2 || to >= 2)) {
        route->minutes += ride->bridge_extra;
        ++route->bridge_legs;
        if (windy_day && ride->wind_bridge_blocked)
            out->open_ok = false;
    }
}

static DayRoute day_route(const Input *in, int day, int previous_hotel, Result *out)
{
    static const Item no_ride = {0};
    int ride_id = in->days[day][RIDE];
    const Item *ride = ride_id ? &in->items[ride_id] : &no_ride;
    int previous_zone = previous_hotel ? in->items[previous_hotel].zone : -1;
    DayRoute route = {0};
    for (int s = AM_SPOT; s <= LODGING; ++s) {
        int id = in->days[day][s];
        if (!id)
            continue;
        const Item *item = &in->items[id];
        int zone = item->zone;
        if (previous_zone >= 0)
            add_leg(in, ride, day, previous_zone, zone, &route, out);
        if (day == 1 && s == PM_SPOT && zone != in->spa_zone) {
            add_leg(in, ride, day, zone, in->spa_zone, &route, out);
            add_leg(in, ride, day, in->spa_zone, zone, &route, out);
        }
        if (s < LODGING && zone == 0)
            route.minutes += ride->stop_extra;
        if (s == AM_SPOT || s == PM_SPOT)
            route.walk_total += item->walk_load;
        previous_zone = zone;
    }
    return route;
}

static Result evaluate(const Input *in)
{
    static const int cliff[GUESTS] = {90, 25, 35, 25, 25, 80};
    Result out = {.rooms_ok = true, .open_ok = true, .polls_used = in->polls_used};
    bool seen[MAX_ITEMS + 1] = {false};
    int last_day[MAX_ITEMS + 1] = {0}, days_used[MAX_ITEMS + 1] = {0};
    int cuisine_counts[MAX_ITEMS + 1] = {0}, cuisine_repeats = 0;
    int previous_hotel = 0;
    for (int d = 0; d < DAYS; ++d) {
        int hotel = in->days[d][LODGING];
        bool fresh[MAX_ITEMS + 1] = {false};
        bool has_activity = false;
        int fresh_lunch_tag = 0;
        bool conflict = d < NIGHTS && room_conflict(in->rooms[d]);
        for (int s = RIDE; s < (d < NIGHTS ? SLOTS : LODGING); ++s) {
            int id = in->days[d][s];
            if (!id) {
                out.open_ok = false;
                continue;
            }
            const Item *item = &in->items[id];
            int minimum = s == LODGING ? 3 : 1;
            if (item->capacity[d > 0 && in->wind][d] < minimum)
                out.open_ok = false;
            if (last_day[id] != d + 1) {
                last_day[id] = d + 1;
                if (++days_used[id] > item->max_uses)
                    out.open_ok = false;
            }
            if (item->kind == SPOT || item->kind == RESTAURANT) {
                if (!(item->open_slots & (1 << s)))
                    out.open_ok = false;
            }
            if (item->kind == RESTAURANT && item->cuisine) {
                if (++cuisine_counts[item->cuisine] > 2)
                    ++cuisine_repeats;
                if (!seen[id]) {
                    if (s == LUNCH)
                        fresh_lunch_tag = item->cuisine;
                    else if (fresh_lunch_tag == item->cuisine)
                        ++cuisine_repeats;
                }
            }
            add_item(in, item, s, seen[id], s == LODGING && conflict, &out);
            if (item->kind == SPOT || item->kind == RESTAURANT) {
                fresh[id] |= !seen[id];
                seen[id] = true;
                has_activity = true;
            }
        }
        if (d < NIGHTS && (has_activity || hotel || in->days[d][RIDE])
            && (!hotel || (in->items[hotel].redlines & ACCESS) || conflict
                || !room_coverage(in->rooms[d])))
            out.rooms_ok = false;
        for (int p = 0; p < PAIRS; ++p) {
            const Pair *pair = &in->pairs[p];
            if (!fresh[pair->first] || !fresh[pair->second])
                continue;
            int flags = in->items[pair->first].redlines | in->items[pair->second].redlines;
            bool hit = false;
            for (int g = 0; g < GUESTS; ++g) {
                if (!(flags & personal_redline[g]) && pair->bonus[g]) {
                    out.pref[g] += pair->bonus[g];
                    hit = true;
                }
            }
            out.synergy_hits += hit;
        }
        DayRoute route = day_route(in, d, previous_hotel, &out);
        int am = in->days[d][AM_SPOT], pm = in->days[d][PM_SPOT];
        int ride = in->days[d][RIDE];
        int units = route.minutes / in->minutes_per_unit;
        if (has_activity)
            units += in->rival_crowd_units[d];
        bool cliff_day = has_activity && units + 2 * route.walk_total > STRAIN_LIMIT;
        bool high_walk = (am && in->items[am].walk_load >= 4
                          && pm && in->items[pm].walk_load >= 4);
        bool double_bridge = route.bridge_legs >= 2;
        out.clash_hits += high_walk + double_bridge;
        out.fatigue_cliff_days += cliff_day;
        bool changed_hotels = d == 1 && hotel && previous_hotel && hotel != previous_hotel;
        for (int g = 0; g < GUESTS; ++g) {
            const Guest *guest = &in->guests[g];
            int excess = route.walk_total - guest->walk_cap;
            out.fatigue[g] += units * guest->fatigue_per_unit
                            + (ride ? in->items[ride].motion_flag : 0) * route.bridge_legs * guest->bus_motion
                            + (excess > 0 ? excess * guest->walk_slope : 0)
                            + (changed_hotels ? guest->hotel_change : 0)
                            + (cliff_day ? cliff[g] : 0);
            out.pref[g] -= (high_walk ? 30 : 0) + (double_bridge ? 25 : 0);
        }
        previous_hotel = hotel;
    }
    for (int g = 0; g < GUESTS; ++g) {
        out.pref[g] -= cuisine_repeats * in->guests[g].cuisine_penalty;
        out.fatigue[g] += in->polls_used * POLL_FATIGUE;
    }
    return out;
}

static int sum(const int values[GUESTS])
{
    int result = 0;
    for (int g = 0; g < GUESTS; ++g)
        result += values[g];
    return result;
}

static void print_array(const char *key, const int values[GUESTS])
{
    printf(",\"%s\":[%d", key, values[0]);
    for (int g = 1; g < GUESTS; ++g)
        printf(",%d", values[g]);
    putchar(']');
}

static void print_result(const Result *out)
{
    int net[GUESTS];
    for (int g = 0; g < GUESTS; ++g)
        net[g] = out->pref[g] - out->fatigue[g];
    printf("{\"accessibility_violations\":%d,\"boat_violations\":%d,\"dietary_violations\":%d",
           out->access, out->boat, out->dietary);
    printf(",\"rooming_ok\":%s,\"open_schedule_ok\":%s,\"transit_fatigue_total\":%d",
           out->rooms_ok ? "true" : "false", out->open_ok ? "true" : "false", sum(out->fatigue));
    print_array("guest_fatigue", out->fatigue);
    print_array("guest_pref", out->pref);
    print_array("guest_net", net);
    printf(",\"group_wellness_net\":%d,\"group_coastal_net\":%d,\"total_net\":%d",
           net[0] + net[3] + net[4], net[1] + net[2] + net[5], sum(net));
    printf(",\"synergy_hits\":%d,\"clash_hits\":%d,\"fatigue_cliff_days\":%d"
           ",\"polls_used\":%d,\"poll_fatigue_total\":%d}\n",
           out->synergy_hits, out->clash_hits, out->fatigue_cliff_days,
           out->polls_used, out->polls_used * POLL_FATIGUE * GUESTS);
}

int main(void)
{
    Input in;
    read_input(&in);
    Result out = evaluate(&in);
    print_result(&out);
    return 0;
}
