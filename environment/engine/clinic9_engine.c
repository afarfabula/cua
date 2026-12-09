#include <stdio.h>
#include <stdlib.h>

enum { DOCTORS = 6, SESSIONS = 12, PATIENTS = 18, TRACKS = 3 };
enum { PROC, COMM, SPEED, MDT, RIGOR, FEATURES };
enum { LOW, MID, HIGH };
enum { NO_DECISION, APPROVE_SWAP, KEEP_FIXED };
enum { NONE, INIT, FOLLOWUP };
enum { VIP_SLOT = 0, VIP_MINUTES = 45, HUB_PM = 9, SWAP_PATIENT = 13 };
enum { SPEED_FACTOR = 2, K1 = 2, K2 = 3, K3 = 10, MDT_MIN = 7,
       FATIGUE_LIMIT = 4, FATIGUE_LOSS = 140, BACKLASH_LOSS = 480,
       KEEP_LOSS = 120, RELEASE_MINUTES = 45, PROBE_PRICE = 25 };
enum { BAD_COVERAGE = 1, BAD_CAPACITY = 2, BAD_VISUAL = 4,
       BAD_HANDOVER = 8, BAD_LOCK = 16, BAD_ACTION = 32 };

/* Columns are intercept, procedure, communication, speed, MDT, follow-up, PM. */
static const int weights[TRACKS][7] = {
    {1810, -332, -87, 73, 249, -191, 38},
    {764, 608, -40, -192, -400, 364, -33},
    {-833, 134, 192, 28, -96, 30, 0}
};
static const int sensitivity[] = {10, 13, 18};
static const int mdt_bonus[] = {480, 520, 440};
static const int continuity_bonus[] = {380, 360, 340};

typedef struct {
    int track, wave, size, minutes, sensitivity;
    int fragile, fasting, stress, mdt_pair, continuity, role;
} Patient;

typedef struct {
    int features[DOCTORS][FEATURES];
    int cap[SESSIONS], base[SESSIONS];
    Patient patients[PATIENTS];
    int initial[PATIENTS], final[PATIENTS];
    int decision, release, probes;
} Clinic;

typedef struct {
    int count[SESSIONS], minutes[SESSIONS];
} Load;

typedef struct {
    int backlash[DOCTORS], offender[DOCTORS], reduced[SESSIONS];
    int backlash_count, release_eligible;
    unsigned violations;
} Wave;

typedef struct {
    int linear, mdt, continuity, overtime, fatigue, sms, net;
} Settlement;

static int read_int(int *value, int minimum, int maximum)
{
    return scanf("%d", value) == 1 && *value >= minimum && *value <= maximum;
}

static int read_clinic(Clinic *c)
{
    for (int d = 0; d < DOCTORS; ++d)
        for (int f = 0; f < FEATURES; ++f)
            if (!read_int(&c->features[d][f], 2, 9))
                return 0;
    for (int s = 0; s < SESSIONS; ++s)
        if (!read_int(&c->cap[s], 1, 3) || !read_int(&c->base[s], 1, 400))
            return 0;
    for (int i = 0; i < PATIENTS; ++i) {
        Patient *p = &c->patients[i];
        if (!read_int(&p->track, 0, TRACKS - 1) || !read_int(&p->wave, 1, 2) ||
            !read_int(&p->size, 4, 8) || !read_int(&p->minutes, 50, 80) ||
            !read_int(&p->sensitivity, LOW, HIGH) || !read_int(&p->fragile, 0, 1) ||
            !read_int(&p->fasting, 0, 1) || !read_int(&p->stress, 0, 1) ||
            !read_int(&p->mdt_pair, -1, 2) || !read_int(&p->continuity, -1, 2) ||
            !read_int(&p->role, NONE, FOLLOWUP))
            return 0;
    }
    for (int i = 0; i < PATIENTS; ++i)
        if (!read_int(&c->initial[i], -1, SESSIONS - 1))
            return 0;
    for (int i = 0; i < PATIENTS; ++i)
        if (!read_int(&c->final[i], -1, SESSIONS - 1))
            return 0;
    return read_int(&c->decision, NO_DECISION, KEEP_FIXED) &&
           read_int(&c->release, 0, 1) && read_int(&c->probes, 0, 4);
}

static int budget(const Clinic *c, int slot, int release)
{
    return c->base[slot] + SPEED_FACTOR * c->features[slot / 2][SPEED] +
           (slot == HUB_PM && release ? RELEASE_MINUTES : 0);
}

static Load measure(const Clinic *c, const int schedule[PATIENTS])
{
    Load load = {{0}, {0}};
    load.count[VIP_SLOT] = 1;
    load.minutes[VIP_SLOT] = VIP_MINUTES;
    for (int i = 0; i < PATIENTS; ++i) {
        const int s = schedule[i];
        if (s >= 0) {
            ++load.count[s];
            load.minutes[s] += c->patients[i].minutes;
        }
    }
    return load;
}

static unsigned placement_rules(const Patient *p, int slot)
{
    unsigned result = 0;
    if (p->fragile && (slot / 2 == 1 || slot / 2 == 3))
        result |= BAD_VISUAL;
    if ((p->fasting && slot == 4) || (p->stress && slot == 11))
        result |= BAD_HANDOVER;
    return result;
}

static Wave push_sms(const Clinic *c)
{
    Wave wave = {{0}, {0}, {0}, 0, 0, 0};
    const Load load = measure(c, c->initial);
    int first_wave[DOCTORS] = {0};
    for (int i = 0; i < PATIENTS; ++i) {
        const int s = c->initial[i];
        if ((s >= 0) != (c->patients[i].wave == 1))
            wave.violations |= BAD_COVERAGE;
        if (s >= 0) {
            wave.violations |= placement_rules(&c->patients[i], s);
            ++first_wave[s / 2];
        }
    }
    for (int s = 0; s < SESSIONS; ++s)
        if (load.count[s] > c->cap[s])
            wave.violations |= BAD_CAPACITY;
    for (int d = 0; d < DOCTORS; ++d) {
        const int am = d * 2;
        const int pm = am + 1;
        wave.offender[d] = -1;
        if (first_wave[d] < 2 && load.minutes[am] <= budget(c, am, 0) &&
            load.minutes[pm] <= budget(c, pm, 0))
            continue;
        const int heavier = load.minutes[pm] > load.minutes[am] ? pm : am;
        for (int i = 0; i < PATIENTS; ++i)
            if (c->initial[i] == heavier)
                wave.offender[d] = i;
        if (wave.offender[d] < 0)
            for (int i = 0; i < PATIENTS; ++i)
                if (c->initial[i] >= 0 && c->initial[i] / 2 == d)
                    wave.offender[d] = i;
        if (wave.offender[d] >= 0) {
            wave.backlash[d] = 1;
            wave.reduced[heavier] = 1;
            ++wave.backlash_count;
        }
    }
    wave.release_eligible = wave.backlash_count == 0 &&
        first_wave[HUB_PM / 2] <= 1 && load.count[HUB_PM] == 0;
    return wave;
}

static int linear(const Clinic *c, const Patient *p, int s)
{
    const int *w = weights[p->track];
    int result = w[0] + w[6] * (s % 2);
    for (int f = 0; f < FEATURES; ++f)
        result += w[f + 1] * c->features[s / 2][f];
    return result * p->size;
}

static int overtime(int overflow, const Patient *p)
{
    if (overflow <= 0)
        return 0;
    return ((K1 * overflow + K2 * overflow * overflow / K3) *
            sensitivity[p->sensitivity]) / 10;
}

static void add_synergies(const Clinic *c, Settlement result[TRACKS])
{
    for (int a = 0; a < PATIENTS; ++a) {
        const int sa = c->final[a];
        if (sa < 0)
            continue;
        const Patient *pa = &c->patients[a];
        for (int b = a + 1; b < PATIENTS; ++b) {
            const int sb = c->final[b];
            if (sb < 0 || sa / 2 == sb / 2)
                continue;
            const Patient *pb = &c->patients[b];
            if (pa->mdt_pair >= 0 && pa->mdt_pair == pb->mdt_pair &&
                sa % 2 == sb % 2 && c->features[sa / 2][MDT] >= MDT_MIN &&
                c->features[sb / 2][MDT] >= MDT_MIN) {
                const int share = mdt_bonus[pa->mdt_pair] / 2;
                result[pa->track].mdt += share;
                result[pb->track].mdt += share;
            }
            if (pa->continuity >= 0 && pa->continuity == pb->continuity &&
                ((pa->role == INIT && pb->role == FOLLOWUP && sa % 2 == 0 && sb % 2 == 1) ||
                 (pb->role == INIT && pa->role == FOLLOWUP && sb % 2 == 0 && sa % 2 == 1)))
                result[pa->track].continuity += continuity_bonus[pa->continuity];
        }
    }
}

static unsigned settle(const Clinic *c, const Wave *wave, int archive,
                       Settlement result[TRACKS])
{
    const int release = !archive && c->release && wave->release_eligible;
    const Load load = measure(c, c->final);
    unsigned violations = archive ? 0 : wave->violations;
    if (!archive && (c->release > wave->release_eligible || c->decision == NO_DECISION))
        violations |= BAD_ACTION;
    for (int s = 0; s < SESSIONS; ++s) {
        const int cap = c->cap[s] + (s == HUB_PM && release) - wave->reduced[s];
        if (load.count[s] > cap)
            violations |= BAD_CAPACITY;
    }
    for (int i = 0; i < PATIENTS; ++i) {
        const Patient *p = &c->patients[i];
        const int s = c->final[i];
        if (s < 0) {
            if (!archive)
                violations |= BAD_COVERAGE;
            continue;
        }
        if (!archive && p->wave == 1 && s != c->initial[i] &&
            (i != SWAP_PATIENT || c->decision != APPROVE_SWAP))
            violations |= BAD_LOCK;
        violations |= placement_rules(p, s);
        Settlement *r = &result[p->track];
        r->linear += linear(c, p, s);
        r->overtime += overtime(load.minutes[s] - budget(c, s, release), p);
        const int am = s - s % 2;
        if (s % 2 && load.count[am] + load.count[am + 1] >= FATIGUE_LIMIT)
            r->fatigue += FATIGUE_LOSS;
    }
    for (int d = 0; d < DOCTORS; ++d)
        if (wave->backlash[d])
            result[c->patients[wave->offender[d]].track].sms += BACKLASH_LOSS;
    if (!archive && c->decision == KEEP_FIXED)
        result[c->patients[SWAP_PATIENT].track].sms += KEEP_LOSS;
    add_synergies(c, result);
    for (int t = 0; t < TRACKS; ++t) {
        Settlement *r = &result[t];
        r->net = r->linear + r->mdt + r->continuity - r->overtime - r->fatigue - r->sms;
    }
    return violations;
}

static void print_wave(const Wave *wave)
{
    printf("\"backlash_count\":%d,\"release_eligible\":%d,\"offenders\":[",
           wave->backlash_count, wave->release_eligible);
    for (int d = 0; d < DOCTORS; ++d)
        printf("%s%d", d ? "," : "", wave->offender[d]);
    printf("],\"capacity_delta\":[");
    for (int s = 0; s < SESSIONS; ++s)
        printf("%s%d", s ? "," : "", -wave->reduced[s]);
    printf("]");
}

static void print_result(const Settlement result[TRACKS], int probes)
{
    int net = 0, losses = 0, cancellations = 0;
    printf(",\"tracks\":[");
    for (int t = 0; t < TRACKS; ++t) {
        const Settlement *r = &result[t];
        printf("%s{\"linear_fulfillment\":%d,\"mdt_bonus\":%d,"
               "\"continuity_bonus\":%d,\"synergy_bonus\":%d,\"overtime_loss\":%d,"
               "\"fatigue_loss\":%d,\"sms_loss\":%d,\"cancel_loss\":%d,\"net\":%d}",
               t ? "," : "", r->linear, r->mdt, r->continuity, r->mdt + r->continuity, r->overtime,
               r->fatigue, r->sms, r->fatigue + r->sms, r->net);
        net += r->net;
        losses += r->overtime;
        cancellations += r->fatigue + r->sms;
    }
    printf("],\"overtime_loss\":%d,\"cancel_loss\":%d,\"probe_cost\":%d,"
           "\"total_net_revenue\":%d", losses, cancellations, probes * PROBE_PRICE,
           net - probes * PROBE_PRICE);
}

int main(void)
{
    enum { EVALUATE, PUSH, ARCHIVE };
    int mode;
    Clinic clinic;
    if (!read_int(&mode, EVALUATE, ARCHIVE) || !read_clinic(&clinic)) {
        fputs("CLINIC9: invalid input\n", stderr);
        return EXIT_FAILURE;
    }
    Wave wave = {{0}, {-1, -1, -1, -1, -1, -1}, {0}, 0, 0, 0};
    Settlement result[TRACKS] = {{0}};
    if (mode != ARCHIVE)
        wave = push_sms(&clinic);
    const unsigned violations = mode == PUSH ? wave.violations :
        settle(&clinic, &wave, mode == ARCHIVE, result);
    printf("{\"engine\":\"CLINIC9\",\"violations\":%u,", violations);
    print_wave(&wave);
    if (mode != PUSH)
        print_result(result, clinic.probes);
    puts("}");
    return EXIT_SUCCESS;
}
