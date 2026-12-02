"""Factory inputs for the active week and the historical observations."""

SUPPLIERS = ["SUP-ALPHA", "SUP-BETA", "SUP-GAMMA", "SUP-DELTA"]
COMPONENTS = ["AUTO-SEC-MCU", "PMIC-HV", "MLCC-X7R", "PHY-ETH", "DDR4-IND", "MOSFET-GAN"]
PRODUCTS = ["ECU-A", "GW-B", "CAM-C"]
MODULES = ["MOD-PWR", "MOD-CTL", "MOD-NET", "MOD-ISP"]
LINE_MODULES = [[0, 1], [0, 2], [2, 3]]
BASE_BOM = [[0, 1, 1, 0, 0, 1], [1, 0, 1, 0, 0, 0],
            [0, 0, 0, 1, 1, 0], [0, 0, 0, 0, 1, 1]]
TARGETS = [12, 14, 11]
CURVES = [[1000] * 5, [997, 991, 980, 960, 923], [995, 988, 975, 950, 914],
          [998, 993, 984, 962, 927], [996, 989, 978, 955, 918],
          [994, 986, 973, 945, 909]]
ECO = {"notice_id": "ECO-A-042", "class": "A", "title": "本周工艺变更通知",
       "bom_changes": [{"module": "MOD-CTL", "component": "C2", "delta": 1},
                       {"module": "MOD-ISP", "component": "C5", "delta": 1}],
       "yield_changes": [{"component": "C3", "knots": {"50": 981, "75": 952, "100": 913}}],
       "protected_component": "AUTO-SEC-MCU"}
FINANCE = {"notice_id": "FIN-B-042", "class": "B", "title": "本周供应链财务公告",
           "currency": "CNY", "deadline_days": 6, "charter_cents": 26000, "freight_unit_cents": 850,
           "scrap_cents": [2200, 1800, 1700], "stop_cents": [2600000, 2300000, 2100000],
           "short_cents": [80000, 72000, 67000],
           "rebates": {"SUP-ALPHA": {"primary_units": 44, "rebate_cents": 28000},
                       "SUP-BETA": {"primary_units": 67, "rebate_cents": 24000}}}
RULES = {"thresholds": [43, 66, 26, 30], "surge": [24, 26, 23, 25],
         "contraction": 35, "slip": 2, "spot_percent": [0, 0, 16, 32], "spot_days": [0, 0, 3, 3],
         "crit": 500, "pwr": 55, "net": 50, "tight": ["C0", "C1", "C3", "C4"],
         "pairs": [[1, 5], [3, 4]]}


def quote(c, role, s, price, cap, suffix=None, lifecycle="ACTIVE", iqc="PASS"):
    return {"quote_id": f"Q-C{c}-{suffix or role}", "component_id": f"C{c}",
            "supplier_id": SUPPLIERS[s], "role": {"PRI": "PRIMARY", "ALT": "ALTERNATE"}[role],
            "unit_price_cny": price / 100, "lead_time_days": 2 if c in (2, 5) else 3,
            "window_cap": cap, "lifecycle_status": lifecycle, "iqc_status": iqc, "status": "ACTIVE"}


QUOTES = [
    quote(0, "PRI", 0, 7700, 12), quote(0, "ALT", 3, 3400, 9),
    quote(1, "PRI", 0, 3800, 18), quote(1, "ALT", 2, 1800, 13),
    quote(2, "PRI", 1, 1150, 14), quote(2, "ALT", 3, 630, 7),
    quote(3, "PRI", 0, 3400, 17), quote(3, "ALT", 2, 1400, 11),
    quote(4, "PRI", 1, 3150, 23), quote(4, "ALT", 3, 1100, 11),
    quote(5, "PRI", 1, 2700, 23), quote(5, "ALT", 2, 1320, 19),
    quote(1, "PRI", 0, 2100, 17, "LEGACY", "EOL_OBSOLETE"),
    quote(4, "PRI", 1, 2200, 18, "LEGACY", "DISCONTINUED"),
    quote(5, "ALT", 2, 950, 15, "LOT-7", iqc="REJECTED_SOLDERABILITY"),
    quote(2, "ALT", 3, 390, 14, "LOT-2", iqc="REJECTED_DELAMINATION"),
]


def abnormal(quote):
    return quote["lifecycle_status"] != "ACTIVE" or quote["iqc_status"] != "PASS"


def effective(base, curves, eco=ECO):
    base = [row[:] for row in base]
    curves = [row[:] for row in curves]
    for change in eco["bom_changes"]:
        base[MODULES.index(change["module"])][int(change["component"][1:])] += change["delta"]
    for change in eco["yield_changes"]:
        for knot, value in change["knots"].items():
            curves[int(change["component"][1:])][int(knot) // 25] = value
    bom = [[sum(base[m][c] for m in modules) for c in range(6)] for modules in LINE_MODULES]
    return bom, curves
