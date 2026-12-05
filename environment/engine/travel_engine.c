#include <ctype.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { DAYS = 3, NIGHTS = 2, GUESTS = 6, ZONES = 4, MAX_ITEMS = 128 };
enum { TRANSPORT, SPOT, RESTAURANT, HOTEL };
enum { RIDE, AM_SPOT, LUNCH, PM_SPOT, DINNER, LODGING, SLOTS };
enum { ACCESS = 1, BOAT = 2, SHELLFISH = 4, PORK_ALCOHOL = 8, NUTS = 16 };

typedef struct {
    int kind, zone, redlines;
    int capacity[2][DAYS];
    int pref[GUESTS];
} Item;

typedef struct {
    int wind, spa_zone, item_count;
    int base[ZONES][ZONES], wind_extra[ZONES][ZONES];
    int fatigue_per_unit[GUESTS], hotel_change[GUESTS];
    Item items[MAX_ITEMS + 1];
    int days[DAYS][SLOTS];
    int rooms[NIGHTS][GUESTS];
} Input;

typedef struct {
    int access, boat, dietary;
    bool rooms_ok, open_ok;
    int pref[GUESTS], fatigue[GUESTS];
} Result;

static void bad_input(void)
{
    fputs("Invalid TRAVEL1 engine input\n", stderr);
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

static void read_matrix(int matrix[ZONES][ZONES])
{
    for (int from = 0; from < ZONES; ++from)
        for (int to = 0; to < ZONES; ++to)
            matrix[from][to] = read_int(0, 1000);
}

/* TRAVEL1 whitespace-delimited protocol, with one-based item/guest indices.
 * Header: wind, spa zone (zero-based), item count. Then base and Day 2 wind
 * increment matrices (row-major, in fatigue units), per-guest fatigue weights,
 * and per-guest hotel change costs. Each item row has kind, zone (-1 for
 * transport), redline bits, 3 baseline capacities, 3 wind capacities, 6 prefs.
 * Finally: three six-slot days and two three-pair room rows (0 means missing).
 */
static void read_input(Input *in)
{
    static const int slot_kind[SLOTS] = {TRANSPORT, SPOT, RESTAURANT, SPOT,
                                         RESTAURANT, HOTEL};
    char magic[9];
    if (!read_token(magic, sizeof magic) || strcmp(magic, "TRAVEL1") != 0)
        bad_input();
    in->wind = read_int(0, 1);
    in->spa_zone = read_int(0, ZONES - 1);
    in->item_count = read_int(1, MAX_ITEMS);
    read_matrix(in->base);
    read_matrix(in->wind_extra);
    for (int g = 0; g < GUESTS; ++g)
        in->fatigue_per_unit[g] = read_int(0, 100);
    for (int g = 0; g < GUESTS; ++g)
        in->hotel_change[g] = read_int(0, 10000);
    for (int i = 1; i <= in->item_count; ++i) {
        Item *item = &in->items[i];
        item->kind = read_int(TRANSPORT, HOTEL);
        item->zone = item->kind == TRANSPORT ? read_int(-1, -1) : read_int(0, ZONES - 1);
        item->redlines = read_int(0, ACCESS | BOAT | SHELLFISH | PORK_ALCOHOL | NUTS);
        for (int wind = 0; wind < 2; ++wind)
            for (int d = 0; d < DAYS; ++d)
                item->capacity[wind][d] = read_int(0, 1000);
        for (int g = 0; g < GUESTS; ++g)
            item->pref[g] = read_int(-10000, 10000);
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

static void add_item(const Item *item, bool repeated, bool conflict, Result *out)
{
    static const int personal_redline[GUESTS] = {ACCESS, SHELLFISH, BOAT, PORK_ALCOHOL, NUTS, 0};
    int flags = item->redlines;
    out->access += (flags & ACCESS) != 0;
    out->boat += (flags & BOAT) != 0;
    out->dietary += ((flags & SHELLFISH) != 0) + ((flags & PORK_ALCOHOL) != 0)
                  + ((flags & NUTS) != 0);
    if (repeated)
        return;
    for (int g = 0; g < GUESTS; ++g)
        if (!(flags & personal_redline[g]) && !(conflict && (g == 3 || g == 5)))
            out->pref[g] += item->pref[g];
}

static int leg(const Input *in, int day, int from, int to)
{
    return in->base[from][to] + (day == 1 && in->wind ? in->wind_extra[from][to] : 0);
}

static int day_fatigue(const Input *in, int day, int previous_hotel)
{
    int previous_zone = previous_hotel ? in->items[previous_hotel].zone : -1;
    int units = 0;
    for (int s = AM_SPOT; s <= LODGING; ++s) {
        int id = in->days[day][s];
        if (!id)
            continue;
        int zone = in->items[id].zone;
        if (previous_zone >= 0)
            units += leg(in, day, previous_zone, zone);
        if (day == 1 && s == PM_SPOT && zone != in->spa_zone)
            units += leg(in, day, zone, in->spa_zone) + leg(in, day, in->spa_zone, zone);
        previous_zone = zone;
    }
    return units;
}

static Result evaluate(const Input *in)
{
    Result out = {.rooms_ok = true, .open_ok = true};
    bool seen[MAX_ITEMS + 1] = {false};
    int previous_hotel = 0;
    for (int d = 0; d < DAYS; ++d) {
        int hotel = in->days[d][LODGING];
        bool conflict = d < NIGHTS && room_conflict(in->rooms[d]);
        if (d < NIGHTS && (!hotel || (in->items[hotel].redlines & ACCESS) || conflict
                          || !room_coverage(in->rooms[d])))
            out.rooms_ok = false;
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
            add_item(item, seen[id], s == LODGING && conflict, &out);
            if (item->kind == SPOT || item->kind == RESTAURANT)
                seen[id] = true;
        }
        int units = day_fatigue(in, d, previous_hotel);
        bool changed_hotels = d == 1 && hotel && previous_hotel && hotel != previous_hotel;
        for (int g = 0; g < GUESTS; ++g)
            out.fatigue[g] += units * in->fatigue_per_unit[g]
                            + (changed_hotels ? in->hotel_change[g] : 0);
        previous_hotel = hotel;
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
    printf(",\"group_wellness_net\":%d,\"group_coastal_net\":%d,\"total_net\":%d}\n",
           net[0] + net[3] + net[4], net[1] + net[2] + net[5], sum(net));
}

int main(void)
{
    Input in;
    read_input(&in);
    Result out = evaluate(&in);
    print_result(&out);
    return 0;
}
