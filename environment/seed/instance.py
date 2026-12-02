"""Factory inputs for the active week."""

SUPPLIERS = ["SUP-ALPHA", "SUP-BETA", "SUP-GAMMA", "SUP-DELTA"]
COMPONENTS = ["AUTO-SEC-MCU", "PMIC-HV", "MLCC-X7R", "PHY-ETH", "DDR4-IND", "MOSFET-GAN"]
PRODUCTS = ["ECU-A", "GW-B", "CAM-C"]
MODULES = ["MOD-PWR", "MOD-CTL", "MOD-NET", "MOD-ISP"]
LINE_MODULES = [[0, 1], [0, 2], [2, 3]]
BASE_BOM = [[0, 1, 1, 0, 0, 1], [1, 0, 1, 0, 0, 0],
            [0, 0, 0, 1, 1, 0], [0, 0, 0, 0, 1, 1]]
TARGETS = [15, 16, 15]
CURVES = [[1000, 1000, 1000], [997, 980, 923], [995, 975, 914],
          [998, 984, 927], [996, 978, 918], [994, 973, 909]]
MAX_PILOTS = 3
ECO = {"notice_id": "ECO-A-042", "class": "A", "title": "本周工艺变更通知",
       "bom_changes": [{"module": "MOD-CTL", "component": "C2", "delta": 1},
                       {"module": "MOD-ISP", "component": "C5", "delta": 1}],
       "yield_changes": [{"component": "C3", "knots": {"50": 981, "100": 913}}],
       "protected_component": "AUTO-SEC-MCU"}
FINANCE = {"notice_id": "FIN-B-042", "class": "B", "title": "本周供应链财务公告",
           "currency": "CNY", "cut_in_deadline_days": 6, "charter_cents": 116000,
           "freight_unit_cents": 850, "pilot_fee_cents": 18000,
           "scrap_cents": [17500, 22500, 15000], "stop_cents": [2600000, 2300000, 2100000],
           "short_cents": [80000, 72000, 67000]}
RULES = {"T_win": 26, "surge_pct": 22, "contraction_pct": 35, "slip_days": 2,
         "spot_pct": [0, 0, 16, 30], "spot_days": [0, 0, 2, 3],
         "tight": ["C0", "C1", "C3"], "crit": 500, "pwr": 70, "net": 60}


def quote(c, role, s, price, cap, suffix=None, lifecycle="ACTIVE", iqc="PASS", *, lead=None):
    return {"quote_id": f"Q-C{c}-{suffix or role}", "component_id": f"C{c}",
            "supplier_id": SUPPLIERS[s], "role": {"PRI": "PRIMARY", "ALT": "ALTERNATE"}[role],
            "unit_price_cny": price / 100, "lead_time_days": lead if lead is not None else (2 if c in (2, 5) else 3),
            "window_cap": cap, "lifecycle_status": lifecycle, "iqc_status": iqc, "status": "ACTIVE"}


QUOTES = [
    quote(0, "PRI", 0, 7700, 16), quote(0, "ALT", 3, 3400, 9),
    quote(1, "PRI", 0, 3500, 20), quote(1, "ALT", 2, 1000, 18),
    quote(2, "PRI", 1, 1350, 43), quote(2, "ALT", 3, 650, 21),
    quote(3, "PRI", 0, 3400, 19), quote(3, "ALT", 2, 900, 19),
    quote(4, "PRI", 1, 3750, 39, lead=4), quote(4, "ALT", 3, 1200, 23),
    quote(5, "PRI", 1, 3000, 46), quote(5, "ALT", 2, 1000, 19, lead=3),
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
            curves[int(change["component"][1:])][int(knot) // 50] = value
    bom = [[sum(base[m][c] for m in modules) for c in range(6)] for modules in LINE_MODULES]
    return bom, curves
