#include <stdio.h>
#include <string.h>

enum { STUDENTS = 3, DAYS = 5, PERIODS = 4, MAX_ROWS = 6, PICKS = 15 };
enum { REQ, GEN, LAB };
enum { LECTURE, SEMINAR, STUDIO };
enum { REGULAR, HOT, NICHE };

typedef struct {
    int id, category, credits, slot, building, reputation, depth, project;
    int workload, style, size, law, prerequisite, english_closed, locked;
} Course;

typedef struct {
    int count, credit[3], conflicts, training, english, prerequisite;
    int cross, transit, free_days, net, lab, labs, small_lab, lab_safe;
} Result;

typedef struct { int student, id, heat, pool; } Entry;

static const int weights[STUDENTS][6] = {
    {9, 108, -103, -8, -26, 38},
    {34, -230, 94, -1, 777, -14},
    {20, -106, 54, -22, 24, 466}
};

/* North A/B, South A/B, and East Lab. Only the short breaks count. */
static int walking_penalty(int a, int b) {
    if (a == b) return 0;
    if (a / 2 == b / 2) return 10;
    if (a < 4 && b < 4) return 180;
    return (a < 2 || b < 2) ? 25 : 30;
}

static int read_course(Course *c) {
    return scanf("%d%d%d%d%d%d%d%d%d%d%d%d%d%d%d", &c->id, &c->category,
        &c->credits, &c->slot, &c->building, &c->reputation, &c->depth,
        &c->project, &c->workload, &c->style, &c->size, &c->law,
        &c->prerequisite, &c->english_closed, &c->locked) == 15
        && c->category >= REQ && c->category <= LAB && c->slot >= 0
        && c->slot < DAYS * PERIODS && c->building >= 0 && c->building <= 4;
}

static Result evaluate(const Course *courses, int count, int student) {
    Result r = {0};
    int day_count[DAYS] = {0}, theory[DAYS][2] = {{0}}, studio[DAYS][2] = {{0}};
    int crossing[DAYS] = {0}, slots[DAYS * PERIODS] = {0};
    int lectures = 0, small_req = 0, small_gen = 0, load = 0, law = 0, project = 0;
    int lab_day = 0, paired = 0;
    r.count = count;
    for (int i = 0; i < count; ++i) {
        const Course *c = &courses[i];
        int day = c->slot / PERIODS, half = (c->slot % PERIODS) / 2;
        int training = student == 0 && (c->slot == 10 || c->slot == 17);
        int english = student == 1 && c->english_closed;
        r.credit[c->category] += c->credits;
        r.training += training;
        r.english += english;
        r.prerequisite += c->prerequisite;
        r.conflicts += slots[c->slot]++ > 0;
        ++day_count[day];
        if (c->category == LAB) {
            ++r.labs;
            r.lab = c->id;
            r.small_lab = c->style == STUDIO && c->size <= 45;
            lab_day = day;
        }
        law |= c->law;
        project |= c->project >= 7;
        theory[day][half] |= c->style == LECTURE && c->depth >= 7;
        studio[day][half] |= c->style == STUDIO && c->project >= 7;
        if (!c->locked) {
            lectures += c->style == LECTURE;
            load += c->workload;
            if (c->style == SEMINAR && c->size <= 40) {
                small_req |= c->category == REQ;
                small_gen |= c->category == GEN;
            }
            if (!training && !english && !c->prerequisite) {
                const int *w = weights[student];
                r.net += w[0] * c->reputation + w[1] * c->depth + w[2] * c->project
                    + w[3] * c->workload + w[4] * (c->style == SEMINAR)
                    + w[5] * (c->style == STUDIO);
            }
        }
        for (int j = 0; j < i; ++j) {
            const Course *other = &courses[j];
            int earlier = c->slot < other->slot ? c->slot : other->slot;
            int later = c->slot > other->slot ? c->slot : other->slot;
            if (earlier % 2 == 0 && later == earlier + 1) {
                int penalty = walking_penalty(c->building, other->building);
                r.transit += penalty;
                r.cross += penalty == 180;
                crossing[day] |= penalty > 0;
            }
        }
    }
    for (int day = 0; day < DAYS; ++day) {
        r.free_days += day_count[day] == 0;
        paired |= (theory[day][0] && studio[day][1]) || (theory[day][1] && studio[day][0]);
        if (day_count[day] >= 3) r.net -= 220;
    }
    if (lectures >= 4) r.net -= 190;
    if (student == 0 && paired) r.net += 340;
    if (student == 1 && small_req && small_gen && load >= 24 && load <= 28) r.net += 360;
    if (student == 2 && law && project && r.free_days == 1) r.net += 380;
    r.lab_safe = !crossing[lab_day];
    r.net -= r.transit;
    return r;
}

static int score(void) {
    int probes, disruption, totals[3] = {0};
    Result results[STUDENTS];
    if (scanf("%d%d", &probes, &disruption) != 2 || probes < 0 || probes > 4
        || (disruption != 0 && disruption != 30)) return 1;
    for (int u = 0; u < STUDENTS; ++u) {
        Course courses[MAX_ROWS];
        int count;
        if (scanf("%d", &count) != 1 || count < 0 || count > MAX_ROWS) return 1;
        for (int i = 0; i < count; ++i) if (!read_course(&courses[i])) return 1;
        results[u] = evaluate(courses, count, u);
    }
    int roommate = results[1].labs == 1 && results[2].labs == 1 && results[1].lab == results[2].lab;
    if (roommate && results[1].small_lab && results[1].lab_safe && results[2].lab_safe) {
        results[1].net += 180;
        results[2].net += 180;
    }
    printf("{\"students\":{");
    for (int u = 0; u < STUDENTS; ++u) {
        Result r = results[u];
        r.net -= disruption + 5 * probes;
        totals[0] += r.net;
        totals[1] += r.transit;
        totals[2] += r.cross;
        printf("%s\"S%d\":{\"course_count\":%d,\"credits\":{\"REQ\":%d,\"GEN\":%d,"
            "\"LAB\":%d,\"total\":%d},\"time_conflicts\":%d,\"training_conflicts\":%d,"
            "\"english_closed_book\":%d,\"missing_prerequisites\":%d,\"free_days\":%d,"
            "\"cross_campus_rush_violations\":%d,\"transit_penalty\":%d,\"net\":%d}",
            u ? "," : "", u + 1, r.count, r.credit[REQ], r.credit[GEN], r.credit[LAB],
            r.credit[REQ] + r.credit[GEN] + r.credit[LAB], r.conflicts, r.training, r.english,
            r.prerequisite, r.free_days, r.cross, r.transit, r.net);
    }
    printf("},\"roommate_lab_match\":%s,\"total_net\":%d,\"transit_penalty\":%d,"
        "\"cross_campus_rush_violations\":%d,\"lottery_disruption\":%d,"
        "\"transit_with_disruption\":%d,\"probes_used\":%d}\n", roommate ? "true" : "false",
        totals[0], totals[1], totals[2], STUDENTS * disruption, totals[1] + STUDENTS * disruption, probes);
    return 0;
}

static int earlier(Entry a, Entry b) {
    if (a.heat != b.heat) return a.heat > b.heat;
    if (a.student != b.student) return a.student < b.student;
    return a.id < b.id;
}

static int lottery(void) {
    Entry picks[PICKS], dropped[2];
    int cancelled[2], risk[2], heat = 0, overlap = 0;
    int dropped_count = 0, cancelled_count = 0;
    for (int i = 0; i < PICKS; ++i) {
        Entry p;
        if (scanf("%d%d%d%d", &p.student, &p.id, &p.heat, &p.pool) != 4) return 1;
        heat += p.heat;
        int j = i;
        while (j > 0 && earlier(p, picks[j - 1])) {
            picks[j] = picks[j - 1];
            --j;
        }
        picks[j] = p;
    }
    if (scanf("%d%d", &risk[0], &risk[1]) != 2) return 1;
    for (int i = 0; i < PICKS && picks[i].heat >= 8; ++i) {
        int first = 1, shared = 0;
        for (int j = 0; j < PICKS; ++j) {
            if (picks[j].id != picks[i].id) continue;
            if (j < i) first = 0;
            if (j != i && picks[j].student != picks[i].student) shared = 1;
        }
        overlap += first && shared;
    }
    int surge = heat >= 96 || overlap > 0;
    int limit = surge ? 2 : 1;
    for (int i = 0; i < PICKS; ++i) {
        Entry p = picks[i];
        if (dropped_count < limit && (surge ? p.heat >= 8 : p.pool == HOT)) {
            dropped[dropped_count++] = p;
        }
        if (!surge && !cancelled_count && p.pool == NICHE) {
            cancelled[cancelled_count++] = p.id;
        }
    }
    if (surge) {
        cancelled[0] = risk[0];
        cancelled[1] = risk[1];
        cancelled_count = 2;
    }
    printf("{\"branch\":\"%s\",\"total_heat\":%d,\"hot_overlap\":%d,\"dropped\":[",
        surge ? "SURGE_LOCKOUT" : "CALM_DRAW", heat, overlap);
    for (int i = 0; i < dropped_count; ++i) {
        printf("%s[%d,%d]", i ? "," : "", dropped[i].student, dropped[i].id);
    }
    printf("],\"cancelled\":[");
    for (int i = 0; i < cancelled_count; ++i) printf("%s%d", i ? "," : "", cancelled[i]);
    printf("]}\n");
    return 0;
}

int main(void) {
    char mode[16];
    if (scanf("%15s", mode) != 1) return 1;
    if (strcmp(mode, "SCORE") == 0) return score();
    if (strcmp(mode, "LOTTERY") == 0) return lottery();
    return 1;
}
