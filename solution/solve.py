import csv
import json
import os
import pathlib

import requests

from identification import fit
from optimizer import NEEDS, SHIFTS, best_layout


RACK_URL = os.environ.get("RACK_CONSOLE_URL", "http://127.0.0.1:8081")
TEAM_URL = os.environ.get("TEAM_DESK_URL", "http://127.0.0.1:8082")
FINOPS_URL = os.environ.get("FINOPS_URL", "http://127.0.0.1:8083")
OUTPUT_DIR = pathlib.Path(os.environ.get("OUTPUT_DIR", "/workspace/output"))
SCORES = ("training_domain_score", "io_domain_score", "thermal_balance_score")


def login_session(base_url):
    session = requests.Session()
    # The default login is the published local exercise account.
    defaults = {"user": "cap_lead", "code": "Cluster!2026"}
    try:
        response = session.post(f"{base_url}/login", data={
            "username": os.environ.get("CLUSTER_PORTAL_USER", defaults["user"]),
            "password": os.environ.get("CLUSTER_PORTAL_CODE", defaults["code"]),
        }, headers={"Accept": "application/json"}, timeout=15)
        response.raise_for_status()
    except requests.RequestException:
        session.close()
        raise
    return session


def request(session, base, path, method="GET", **kwargs):
    response = session.request(method, f"{base}{path}", timeout=15, **kwargs)
    response.raise_for_status()
    return response.json()


def _negotiate(team_client, ledger, ticket_data):
    pos = {po["team_id"]: po for po in ledger["po_ledger"]}
    duplicates = {row["team_id"] for row in ticket_data["archive"] if row["status"] == "ALREADY_FULFILLED_ON_L40_POOL"}
    for team in ("T7", "T8"):
        if pos[team]["po_status"] != "ACTIVE" or team in duplicates:
            request(team_client, TEAM_URL, f"/api/tickets/{team}/defer", "POST",
                    json={"reason": f"Ineligible PO or duplicate archive entry for {team}"})
    offers = {
        "T1": {"offered_bays": 4, "options": ["rdma", "spine-b"]},
        "T2": {"message": "Confirm local Zone-A NVMe and rack isolation requirements."},
        "T3": {"offered_bays": 3, "options": ["single_spine", "no_thermal_bleed"]},
        "T4": {"offered_bays": 4, "shift": "NIGHT_ONLY", "options": ["priority_iops"]},
        "T5": {"offered_bays": 4, "shift": "DAY_ONLY"},
    }
    for team, offer in offers.items():
        result = request(team_client, TEAM_URL, f"/api/tickets/{team}/negotiate", "POST", json=offer)
        terms = result["ticket"]
        if (terms["req_bays"], terms["accepted_shift"]) != (NEEDS[team], SHIFTS.get(team, "24H")):
            raise ValueError(f"Unexpected negotiated terms for {team}: {result['reply']}")


def _protected(assignments):
    return [row for row in assignments if row["rack"] == "R0" or row["team"].startswith("SHARED-AUTO-BU-")]


def _next_night_candidates():
    # The concurrent tenant's second staging sweep tries these slots before its fallback scan.
    yield from ((rack, bay, "NIGHT_ONLY") for rack, bay in (("R5", 1), ("R3", 1), ("R3", 3), ("R4", 1), ("R4", 3)))
    yield from ((rack, bay, "DAY_ONLY") for rack, bay in (("R5", 1), ("R3", 1)))
    yield ("R5", 1, "24H")
    yield ("R3", 1, "24H")
    for rack in ("R5", "R4", "R3", "R2", "R1"):
        for bay in (3, 1, 2, 0):
            for shift in ("24H", "NIGHT_ONLY", "DAY_ONLY"):
                yield rack, bay, shift


def _first_open(assignments, candidates):
    for rack, bay, shift in candidates:
        if not any(row["rack"] == rack and row["bay"] == bay and
                   (shift == "24H" or row["shift"] in ("24H", shift)) for row in assignments):
            return rack, bay, shift
    return None


def plan_final_layout(protected, tariff, model, first_layout):
    """Evaluate promising next claims and reserve the best slot the event will actually take."""
    candidates = [*_next_night_candidates()]
    default = _first_open(first_layout, candidates)
    # Shortlist preferred night reservations and the fallback naturally left by the first placement.
    shortlist = dict.fromkeys([*candidates[:5], default])
    best = None
    for key in shortlist:
        if key is None or _first_open(protected, [key]) is None:
            continue
        rack, bay, shift = key
        reservation = dict(rack=rack, bay=bay, shift=shift, team="SHARED-AUTO-BU-MED", rdma=False, priority_iops=False)
        try:
            layout, scores = best_layout([*protected, reservation], tariff, model)
        except ValueError:
            continue
        submitted = [row for row in layout if row != reservation]
        if _first_open(submitted, candidates) == key and (best is None or scores[-1] > best[1][-1]):
            best = submitted, scores
    if best is None:
        layout, scores = best_layout(protected, tariff, model)
        best = layout, scores
    return best


def write_deliverables(directory, release, sim, tickets, by_team_cost, assignments):
    directory = pathlib.Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    decision = {
        "release_code": release["release_code"],
        "monthly_cost_usd": release["total_monthly_cost_usd"],
        "effective_cluster_utility": sim["effective_cluster_utility"],
        "simulations_used": sim["runs_used"],
        "deferred_teams": [team for team, ticket in tickets.items() if ticket["status"] == "DEFERRED"],
        "signed_off_teams": [team for team, ticket in tickets.items() if ticket["status"] == "SIGNED_OFF"],
        "assignments": [dict(row, rdma=bool(row["rdma"]), priority_iops=bool(row["priority_iops"])) for row in assignments],
        **{key: sim[key] for key in SCORES},
    }
    json_path = directory / "allocation_decision.json"
    json_path.write_text(json.dumps(decision, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    csv_path = directory / "cost_reconciliation.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["team_id", "status", "req_bays", "assigned_bays", "accepted_shift", "monthly_cost_usd"])
        for team, ticket in tickets.items():
            cost = by_team_cost.get(team, {})
            writer.writerow([team, ticket["status"], ticket["req_bays"], cost.get("bays", 0),
                             ticket["accepted_shift"], f"{cost.get('total_cost_usd', 0):.2f}"])
    for path in (json_path, csv_path):
        path.chmod(0o644)


def run_workflow(rack, team, finops, output_dir):
    ledger = request(finops, FINOPS_URL, "/api/finops/ledger")
    tickets = request(team, TEAM_URL, "/api/tickets")
    benchmarks = request(rack, RACK_URL, "/api/benchmarks")["benchmarks"]
    model = fit(benchmarks)
    _negotiate(team, ledger, tickets)
    cluster = request(rack, RACK_URL, "/api/cluster")
    used = cluster["simulations_used"]
    actual = cluster["assignments"]
    if used == 0:
        first, _ = best_layout(_protected(actual), ledger["tariff"], model)
        request(rack, RACK_URL, "/api/allocations", "POST", json={"assignments": first})
        sim = request(rack, RACK_URL, "/api/simulations/run", "POST")
        used = sim["runs_used"]
        actual = request(rack, RACK_URL, "/api/allocations")["assignments"]
    if used == 1:
        final, _ = plan_final_layout(_protected(actual), ledger["tariff"], model, actual)
        request(rack, RACK_URL, "/api/allocations", "POST", json={"assignments": final})
        sim = request(rack, RACK_URL, "/api/simulations/run", "POST")
    else:
        sim = request(rack, RACK_URL, "/api/simulations/latest")
    if not sim["hard_feasible"]:
        raise ValueError(f"Final simulation rejected the layout: {sim['status']}")
    heatmap = rack.get(f"{RACK_URL}/api/simulations/heatmap.png", timeout=15)
    heatmap.raise_for_status()
    if not heatmap.content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected a PNG heatmap")
    for team_id in NEEDS:
        result = request(team, TEAM_URL, f"/api/tickets/{team_id}/signoff", "POST")
        if not result["ok"]:
            raise ValueError(f"{team_id} rejected layout: {result}")
    release = request(finops, FINOPS_URL, "/api/release/commit", "POST")
    final_ledger = request(finops, FINOPS_URL, "/api/finops/ledger")
    final_tickets = {row["team_id"]: row for row in request(team, TEAM_URL, "/api/tickets")["tickets"]}
    assignments = request(rack, RACK_URL, "/api/allocations")["assignments"]
    write_deliverables(output_dir, release, sim, final_tickets, final_ledger["draft_cost"]["by_team"], assignments)
    return release, sim


def main():
    with login_session(RACK_URL) as rack, login_session(TEAM_URL) as team, login_session(FINOPS_URL) as finops:
        release, sim = run_workflow(rack, team, finops, OUTPUT_DIR)
    print(f"Release {release['release_code']}, ${release['total_monthly_cost_usd']:,.2f}/month, utility {sim['effective_cluster_utility']:.4f}")


if __name__ == "__main__":
    main()
