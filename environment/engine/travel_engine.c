#include <ctype.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { DAYS = 3, NIGHTS = 2, GUESTS = 6, ATTRS = 5, ZONES = 4, MAX_ITEMS = 128 };
enum { TRANSPORT, SPOT, RESTAURANT, HOTEL };
enum { RIDE, AM_SPOT, LUNCH, PM_SPOT, DINNER, LODGING, SLOTS };
enum { ZONE_A, ZONE_B, ZONE_C, ZONE_D };
enum { ACCESS = 1, BOAT = 2, SHELLFISH = 4, PORK_ALCOHOL = 8, NUTS = 16 };
enum { HERITAGE, COASTAL, RELAX, FOOD, CRAFT };
enum { NO_CUISINE, FISH, HOME, NOODLE, SOUP, VEG };
enum { S1_HERITAGE_HOME_VEG, S2_CRAFT_RELAX_SOUP_QUIET, S3_COASTAL_HERITAGE_FISH,
       S4_COASTAL_CRAFT_LOWHEAT, SYNERGIES };
enum { POLL_FATIGUE = 3, STRAIN_LIMIT = 15 };
static const int personal_redline[GUESTS] = {ACCESS, SHELLFISH, BOAT, PORK_ALCOHOL, NUTS, 0};
static const int synergy_bonus[SYNERGIES][GUESTS] = {
    {150, 0, 0, 150, 150, 0}, {120, 40, 40, 120, 120, 40},
    {0, 155, 155, 0, 0, 150}, {0, 120, 120, 0, 0, 120},
};

typedef struct {
    int kind, zone, redlines;
    int capacity[2][DAYS];
    int max_uses, open_slots, best_slot, cuisine, walk_load, noise_level, popularity, attrs[ATTRS];
    int bridge_extra, stop_extra, motion_flag, wind_bridge_blocked;
} Item;

typedef struct {
    int weights[ATTRS], slot_bonus, cuisine_penalty;
    int fatigue_per_unit, bus_motion, hotel_change, walk_cap, walk_slope;
} Guest;

typedef struct {
    int wind, spa_zone, item_count, minutes_per_unit;
    int polls_used, rival_crowd_units[DAYS];
    int base[ZONES][ZONES], wind_extra[ZONES][ZONES];
    Guest guests[GUESTS];
    Item items[MAX_ITEMS + 1];
    int days[DAYS][SLOTS];
    int rooms[NIGHTS][GUESTS];
} Input;

typedef struct {
    int access, boat, dietary;
    bool rooms_ok, open_ok;
    int pref[GUESTS], fatigue[GUESTS];
    int day_pref[DAYS], day_fatigue[DAYS];
    int fatigue_cliff_days, polls_used;
} Result;

static void bad_input(void)
{
    fputs("Invalid TRAVEL5 engine input\n", stderr);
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

/* TRAVEL5 uses whitespace, with one-based booked-item and room guest IDs.
 * After the header and two minute matrices come six guest coefficient rows,
 * item rows (including slot bits, cuisine, noise and popularity), three plan rows, and
 * two room rows. The serializer is environment/seed/init_db.py.
 */
static void read_input(Input *in)
{
    static const int slot_kind[SLOTS] = {TRANSPORT, SPOT, RESTAURANT, SPOT,
                                         RESTAURANT, HOTEL};
    char magic[9];
    if (!read_token(magic, sizeof magic) || strcmp(magic, "TRAVEL5") != 0)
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
        item->cuisine = read_int(NO_CUISINE, VEG);
        item->walk_load = read_int(0, 100);
        item->noise_level = read_int(0, item->kind == TRANSPORT ? 0 : 5);
        item->popularity = read_int(0, 10);
        item->bridge_extra = read_minutes(in->minutes_per_unit);
        item->stop_extra = read_minutes(in->minutes_per_unit);
        item->motion_flag = read_int(0, 1);
        item->wind_bridge_blocked = read_int(0, 1);
        for (int a = 0; a < ATTRS; ++a)
            item->attrs[a] = read_int(0, 100);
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
                     bool repeated, bool conflict, int pref[GUESTS], Result *out)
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
            pref[g] += guest->weights[a] * item->attrs[a];
        if (slot == item->best_slot)
            pref[g] += guest->slot_bonus;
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
    if (from != to && (from >= ZONE_C || to >= ZONE_C)) {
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
        if (s < LODGING && zone == ZONE_A)
            route.minutes += ride->stop_extra;
        if (s == AM_SPOT || s == PM_SPOT)
            route.walk_total += item->walk_load;
        previous_zone = zone;
    }
    return route;
}

static unsigned synergy_mask(const Input *in, int day, unsigned eligible, int walk, int heat)
{
    const int *slots = in->days[day];
    bool heritage = false, coastal_heritage = false, coastal_craft = false;
    unsigned craft = 0, relax = 0;
    unsigned mask = 0;
    for (int s = AM_SPOT; s <= PM_SPOT; s += 2) {
        unsigned bit = 1u << s;
        if (!(eligible & bit))
            continue;
        const Item *spot = &in->items[slots[s]];
        heritage |= spot->attrs[HERITAGE] >= 5 && spot->noise_level <= 2 && spot->best_slot == s;
        coastal_heritage |= spot->attrs[COASTAL] >= 5 && spot->attrs[HERITAGE] >= 5;
        coastal_craft |= spot->attrs[COASTAL] >= 4 && spot->attrs[CRAFT] >= 4 && spot->best_slot == s;
        if (spot->noise_level == 1) {
            if (spot->attrs[CRAFT] >= 4)
                craft |= bit;
            if (spot->attrs[RELAX] >= 5)
                relax |= bit;
        }
    }
    bool craft_relax = ((craft & (1u << AM_SPOT)) && (relax & (1u << PM_SPOT)))
                    || ((craft & (1u << PM_SPOT)) && (relax & (1u << AM_SPOT)));
    const Item *lunch = &in->items[slots[LUNCH]];
    const Item *dinner = &in->items[slots[DINNER]];
    bool lunch_ok = eligible & (1u << LUNCH);
    bool dinner_ok = eligible & (1u << DINNER);
    bool quiet_veg = dinner_ok && dinner->cuisine == VEG && dinner->noise_level <= 2;
    if (heritage && walk <= 4 && lunch_ok && lunch->cuisine == HOME
        && quiet_veg && dinner->noise_level == 1)
        mask |= 1u << S1_HERITAGE_HOME_VEG;
    if (craft_relax && lunch_ok && lunch->cuisine == SOUP && lunch->noise_level <= 2 && quiet_veg)
        mask |= 1u << S2_CRAFT_RELAX_SOUP_QUIET;
    if (coastal_heritage && dinner_ok && dinner->cuisine == FISH
        && dinner->best_slot == DINNER && dinner->noise_level <= 2)
        mask |= 1u << S3_COASTAL_HERITAGE_FISH;
    if (coastal_craft && heat <= 22
        && ((lunch_ok && lunch->cuisine == HOME && lunch->noise_level <= 2)
            || (dinner_ok && dinner->cuisine == HOME && dinner->noise_level <= 2)))
        mask |= 1u << S4_COASTAL_CRAFT_LOWHEAT;
    return mask;
}

static void add_synergies(const Input *in, int day, unsigned fresh, int walk, int heat,
                          unsigned *used, int pref[GUESTS])
{
    unsigned awarded = 0;
    const int *slots = in->days[day];
    for (int g = 0; g < GUESTS; ++g) {
        unsigned eligible = fresh;
        for (int s = AM_SPOT; s <= DINNER; ++s)
            if (in->items[slots[s]].redlines & personal_redline[g])
                eligible &= ~(1u << s);
        unsigned mask = synergy_mask(in, day, eligible, walk, heat) & ~*used;
        for (int p = 0; p < SYNERGIES; ++p) {
            if ((mask & (1u << p)) && synergy_bonus[p][g]) {
                pref[g] += synergy_bonus[p][g];
                awarded |= 1u << p;
            }
        }
    }
    *used |= awarded;
}

static Result evaluate(const Input *in)
{
    static const int cliff[GUESTS] = {110, 35, 45, 35, 35, 95};
    static const int recovery[GUESTS] = {15, 5, 10, 5, 10, 15};
    static const int carryover[GUESTS] = {30, 10, 15, 10, 15, 30};
    Result out = {.rooms_ok = true, .open_ok = true, .polls_used = in->polls_used};
    bool seen[MAX_ITEMS + 1] = {false};
    int last_day[MAX_ITEMS + 1] = {0}, days_used[MAX_ITEMS + 1] = {0};
    int cuisine_counts[VEG + 1] = {0};
    int previous_hotel = 0;
    unsigned used_synergies = 0;
    bool previous_high_pace = false;
    bool rest_days[DAYS] = {false};
    for (int d = 0; d < DAYS; ++d) {
        int hotel = in->days[d][LODGING];
        int pref[GUESTS] = {0}, cuisine_repeats = 0;
        unsigned fresh = 0;
        bool has_activity = false;
        int heat = 0;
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
            add_item(in, item, s, seen[id], s == LODGING && conflict, pref, &out);
            if (item->kind == SPOT || item->kind == RESTAURANT) {
                if (!seen[id])
                    fresh |= 1u << s;
                seen[id] = true;
                has_activity = true;
                heat += item->popularity;
            }
        }
        if (d < NIGHTS && (has_activity || hotel || in->days[d][RIDE])
            && (!hotel || (in->items[hotel].redlines & ACCESS) || conflict
                || !room_coverage(in->rooms[d])))
            out.rooms_ok = false;
        DayRoute route = day_route(in, d, previous_hotel, &out);
        add_synergies(in, d, fresh, route.walk_total, heat, &used_synergies, pref);
        int am = in->days[d][AM_SPOT], pm = in->days[d][PM_SPOT];
        int ride = in->days[d][RIDE];
        int units = route.minutes / in->minutes_per_unit;
        if (has_activity)
            units += in->rival_crowd_units[d];
        int noise = (am ? in->items[am].noise_level : 0) + (pm ? in->items[pm].noise_level : 0);
        int strain = units + 2 * route.walk_total + (noise >= 6 ? 3 : 0);
        bool cliff_day = has_activity && strain > STRAIN_LIMIT;
        bool high_pace = has_activity && (route.walk_total >= 5 || noise >= 4);
        rest_days[d] = has_activity && !high_pace && units <= 4 && !cliff_day;
        bool noise_walk = route.walk_total * noise >= 40;
        bool spa_noise = d == 1 && pm && (in->items[pm].noise_level >= 3
                                         || in->items[pm].zone != ZONE_B);
        bool double_bridge = route.bridge_legs >= 2;
        out.fatigue_cliff_days += cliff_day;
        bool changed_hotels = d == 1 && hotel && previous_hotel && hotel != previous_hotel;
        for (int g = 0; g < GUESTS; ++g) {
            const Guest *guest = &in->guests[g];
            int excess = route.walk_total - guest->walk_cap;
            int fatigue = units * guest->fatigue_per_unit
                            + (ride ? in->items[ride].motion_flag : 0) * route.bridge_legs * guest->bus_motion
                            + (excess > 0 ? excess * guest->walk_slope : 0)
                            + (changed_hotels ? guest->hotel_change : 0)
                            + (cliff_day ? cliff[g] : 0)
                            + (previous_high_pace && high_pace ? carryover[g] : 0)
                            - (rest_days[d] ? recovery[g] : 0);
            pref[g] -= (noise_walk ? 50 : 0) + (double_bridge ? 25 : 0)
                     + (spa_noise && (g == 0 || g == 3 || g == 4) ? 55 : 0)
                     + cuisine_repeats * guest->cuisine_penalty;
            out.pref[g] += pref[g];
            out.fatigue[g] += fatigue;
            out.day_pref[d] += pref[g];
            out.day_fatigue[d] += fatigue;
        }
        previous_hotel = hotel;
        previous_high_pace = high_pace;
    }
    for (int g = 0; g < GUESTS; ++g) {
        out.fatigue[g] += in->polls_used * POLL_FATIGUE;
        /* Apply the original trip-wide floor after coordination. Attribute
         * unused recovery to the most recent recovery days. */
        for (int d = DAYS - 1; d >= 0 && out.fatigue[g] < 0; --d) {
            if (!rest_days[d])
                continue;
            int unused = -out.fatigue[g] < recovery[g] ? -out.fatigue[g] : recovery[g];
            out.fatigue[g] += unused;
            out.day_fatigue[d] += unused;
        }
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

static void print_array(const char *key, const int values[], int count)
{
    printf(",\"%s\":[%d", key, values[0]);
    for (int i = 1; i < count; ++i)
        printf(",%d", values[i]);
    putchar(']');
}

static void print_result(const Result *out)
{
    int net[GUESTS];
    int day_net[DAYS];
    for (int g = 0; g < GUESTS; ++g)
        net[g] = out->pref[g] - out->fatigue[g];
    for (int d = 0; d < DAYS; ++d)
        day_net[d] = out->day_pref[d] - out->day_fatigue[d];
    printf("{\"accessibility_violations\":%d,\"boat_violations\":%d,\"dietary_violations\":%d",
           out->access, out->boat, out->dietary);
    printf(",\"rooming_ok\":%s,\"open_schedule_ok\":%s,\"transit_fatigue_total\":%d",
           out->rooms_ok ? "true" : "false", out->open_ok ? "true" : "false", sum(out->fatigue));
    print_array("guest_fatigue", out->fatigue, GUESTS);
    print_array("guest_pref", out->pref, GUESTS);
    print_array("guest_net", net, GUESTS);
    print_array("day_pref", out->day_pref, DAYS);
    print_array("day_fatigue", out->day_fatigue, DAYS);
    print_array("day_net", day_net, DAYS);
    printf(",\"group_wellness_net\":%d,\"group_coastal_net\":%d,\"total_net\":%d",
           net[0] + net[3] + net[4], net[1] + net[2] + net[5], sum(net));
    printf(",\"fatigue_cliff_days\":%d"
           ",\"polls_used\":%d,\"poll_fatigue_total\":%d}\n",
           out->fatigue_cliff_days, out->polls_used, out->polls_used * POLL_FATIGUE * GUESTS);
}

int main(void)
{
    Input in = {0};
    read_input(&in);
    Result out = evaluate(&in);
    print_result(&out);
    return 0;
}
