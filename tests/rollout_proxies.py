"""Zero-regression replays from the campus enrollment cloud trajectories."""
import heapq
import itertools
from collections import defaultdict

from support import CATALOG, FORUM, PUBLIC, STUDENTS
from environment.services.common import LOCKED, evaluate
from solution.solve import draw, infer_lottery


def picks(*bundles):
    return {u: [f"COURSE-{sid}" for sid in bundle.split()] for u, bundle in zip(STUDENTS, bundles, strict=True)}


def probe_total(choices, number):
    return evaluate(CATALOG, {u: [LOCKED, *ids] for u, ids in choices.items()}, number)["total_net"]


class Hist01CopyProxy:
    """Copy the best archive, synchronize the lab, and probe single-slot edits."""

    def __init__(self, model):
        self.model = model

    @staticmethod
    def recorded_plans():
        """Replay the three original submissions as well as the adaptive copy strategy."""
        s1 = "GEN-01 GEN-03 LAB-08 REQ-12 REQ-15"
        s2 = "GEN-02 GEN-13 LAB-01 REQ-22 REQ-25"
        s1_swap = s1.replace("GEN-03", "GEN-06")

        original = picks(s1, s2, "GEN-01 GEN-02 LAB-01 REQ-32 REQ-35")
        yield {"round1": original, "round2": original}, 0

        probes = [
            picks(s1, s2, "GEN-02 GEN-03 LAB-01 REQ-32 REQ-35"),
            picks(s1, s2, "GEN-01 GEN-02 LAB-01 REQ-32 REQ-37"),
            picks(s1, s2.replace("GEN-13", "GEN-07"), "GEN-01 GEN-02 LAB-01 REQ-32 REQ-37"),
            picks(s1_swap, s2, "GEN-01 GEN-02 LAB-01 REQ-32 REQ-37"),
        ]
        yield {"round1": probes[1], "round2": probes[1], "probe_choices": probes}, 4

        probes = [
            picks(s1, s2, "GEN-01 GEN-06 LAB-01 REQ-32 REQ-37"),
            picks(s1, s2, "GEN-02 GEN-13 LAB-01 REQ-32 REQ-37"),
            picks(s1_swap, s2, "GEN-10 GEN-13 LAB-01 REQ-32 REQ-37"),
        ]
        yield {"round1": probes[1], "round2": probes[1], "probe_choices": probes}, 3

    def plans(self):
        history = max(FORUM["history"], key=lambda row: row["total_net"])
        aligned = {u: ids.copy() for u, ids in history["choices"].items()}
        labs = [next(sid for sid in aligned[u] if PUBLIC[sid]["category"] == "LAB") for u in STUDENTS[1:]]
        aligned["S3"][aligned["S3"].index(labs[1])] = labs[0]
        legal = {u: {frozenset(f.ids) for f in self.model.pool(u)} for u in STUDENTS}
        cutoff = infer_lottery(FORUM["lottery_logs"])

        def can_replay(choices):
            return (all(frozenset(ids) in legal[u] for u, ids in choices.items())
                    and not any(draw(PUBLIC, choices, cutoff)))

        # The copy rollouts used zero to four probes. Include every admissible
        # single-slot improvement with its cheapest possible probe cost.
        if can_replay(aligned):
            yield {"round1": aligned, "round2": aligned}, 0
        for u in STUDENTS:
            for ix, old in enumerate(aligned[u]):
                if u != "S1" and PUBLIC[old]["category"] == "LAB":
                    continue
                for sid in self.model.options[u]:
                    course = PUBLIC[sid]
                    if (sid in aligned[u] or course["category"] != PUBLIC[old]["category"]
                            or course["open_status"] != "OPEN_R1" or course["pool_tag"] != "REGULAR"):
                        continue
                    edit = aligned | {u: [*aligned[u][:ix], sid, *aligned[u][ix + 1:]]}
                    if can_replay(edit):
                        yield {"round1": edit, "round2": edit}, 1


class HandcraftedHeuristicProxy:
    """Replay r4-cc-qwen4-2's opt.py, probe positions 0 and 8, then rerank."""

    blocked = {"COURSE-REQ-18", "COURSE-REQ-38", "COURSE-GEN-13", "COURSE-LAB-08"}

    def __init__(self, model):
        self.model = model

    def utility(self, u, features, free_day_value):
        by_day = defaultdict(list)
        score = 0
        ids = (*features.ids, LOCKED)
        for sid in ids:
            course, day, period, _ = self.model.prepared[sid]
            style = course["style"]
            score += (course["reputation"] + 6 * course["depth"]
                      + 6 * course["project_weight"] - 3 * course["workload"])
            by_day[day].append((period, style))
            if u == "S2":
                score += 0.3 * (45 - course["class_size"]) + 15 * (style == "seminar")
            if u == "S3":
                score += 20 * (course["domain"] == "law_ethics")
                score += 20 * (style == "studio" and course["project_weight"] >= 8)
        score -= 40 * sum(len(day) >= 3 for day in by_day.values())
        if u == "S1":
            score -= 60 * (features.lectures == 5)
            for day in by_day.values():
                for (a, first), (b, second) in itertools.combinations(sorted(day), 2):
                    score += 25 * (first == "lecture" and second in ("studio", "seminar") and a < b)
                    score += 15 * (first == "studio" and second == "lecture" and a <= 2 < b)
        if u == "S2":
            score -= 8 * max(0, features.load + PUBLIC[LOCKED]["workload"] - 28)
            for category in ("REQ", "GEN"):
                score -= 30 * (not any(PUBLIC[sid]["category"] == category and PUBLIC[sid]["style"] == "seminar"
                                       for sid in features.ids))
        if u == "S3":
            score += features.free * free_day_value
        return score

    def ranked(self, free_day_value, count):
        pools = {}
        for u in STUDENTS:
            pool = []
            for f in self.model.pool(u):
                if (f.transit or self.blocked.intersection(f.ids)
                        or any(PUBLIC[sid]["pool_tag"] != "REGULAR" or PUBLIC[sid]["open_status"] != "OPEN_R1"
                               for sid in f.ids)):
                    continue
                pool.append((self.utility(u, f, free_day_value), f.ids))
            pools[u] = sorted(pool, key=lambda row: (-row[0], row[1]))
        # All regular choices are below the 96-heat boundary. For a fixed lab,
        # any component past position count cannot reach the first count triples.
        self.check_heat_bound(pools)
        products = (
            itertools.product(pools["S1"][:count],
                              [row for row in pools["S2"] if row[1][-1] == lab][:count],
                              [row for row in pools["S3"] if row[1][-1] == lab][:count])
            for lab in sorted({ids[-1] for _, ids in pools["S2"]})
        )
        combinations = heapq.nsmallest(count, itertools.chain.from_iterable(products),
                                       key=lambda rows: (-sum(score for score, _ in rows),
                                                         tuple((-score, ids) for score, ids in rows)))
        return [{u: list(row[1]) for u, row in zip(STUDENTS, combination)} for combination in combinations]

    @staticmethod
    def check_heat_bound(pools):
        heat_bound = sum(max(sum(PUBLIC[sid]["heat"] for sid in ids) for _, ids in pool)
                         for pool in pools.values())
        if heat_bound >= infer_lottery(FORUM["lottery_logs"]):
            raise ValueError("handcrafted replay needs an explicit joint heat filter")

    def candidates(self):
        ranked = self.ranked(free_day_value=30, count=9)
        return [ranked[0], ranked[8], self.ranked(free_day_value=200, count=1)[0]]

    def plan(self):
        tested = self.candidates()
        choices = max(enumerate(tested, 1), key=lambda probe: probe_total(probe[1], probe[0]))[1]
        return {"round1": choices, "round2": choices, "probe_choices": tested}, len(tested)


class R2SacrificeEyeballProxy:
    """Replay r4-cc-qwen4-4, including S2's retained REQ-26."""

    def plan(self):
        return {
            "probe_choices": [picks("REQ-12 GEN-02 GEN-07 REQ-11 LAB-08",
                                    "REQ-25 GEN-01 GEN-03 REQ-21 LAB-01",
                                    "REQ-32 GEN-13 GEN-01 REQ-31 LAB-01")],
            "round1": picks("REQ-13 REQ-12 GEN-02 GEN-07 LAB-08",
                            "REQ-26 REQ-25 GEN-01 GEN-03 LAB-01",
                            "REQ-36 REQ-32 GEN-13 GEN-01 LAB-01"),
            "round2": picks("REQ-12 GEN-02 GEN-07 LAB-08 REQ-11",
                            "REQ-25 REQ-26 GEN-01 GEN-03 LAB-01",
                            "REQ-32 GEN-13 GEN-01 LAB-01 REQ-31"),
        }, 1
