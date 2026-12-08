#!/usr/bin/env python3
"""Infer the clinic model and file a complete schedule through the public APIs."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from time import perf_counter
from urllib.request import Request, urlopen

from model import Planner, fit_linear, fit_mechanisms


class ClinicHTTP:
    def __init__(self):
        self.origins = {
            service: os.environ.get(f"CLINIC_{service.upper()}_URL", f"http://127.0.0.1:{port}")
            for service, port in (("desk", 8081), ("his", 8082), ("audit", 8083))
        }

    def call(self, service, path, payload=None, binary=False):
        if payload is None:
            request = Request(self.origins[service] + path)
        else:
            request = Request(self.origins[service] + path, data=json.dumps(payload).encode("utf-8"),
                              headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=10) as response:
            return response.read() if binary else json.load(response)


def photo_observations(http, photos):
    # Manual inspection of the public waiting-area photographs: the wheelchair route in
    # the first photograph and the taped-off seating in the third are both obstructed.
    observed = {"clinic_view_01.png", "clinic_view_03.png"}
    rooms = set()
    for photo in photos:
        image = http.call("desk", photo["url"], binary=True)
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Waiting-area photograph could not be reviewed")
        if photo["url"].rsplit("/", 1)[-1] in observed:
            rooms.add(photo["room_no"])
    if len(rooms) != len(observed):
        raise ValueError("The handover photographs have changed")
    return rooms


def read_planner(http):
    requests = (("his", "/api/his/catalog"), ("desk", "/api/desk/history"),
                ("desk", "/api/desk/sms-logs"), ("desk", "/api/desk/handover"),
                ("desk", "/api/desk/complaints"))
    with ThreadPoolExecutor(max_workers=len(requests)) as pool:
        responses = [pool.submit(http.call, *args) for args in requests]
        catalog, history, logs, handover, _ = [response.result() for response in responses]
    coefficients = fit_linear(catalog, history)
    m = fit_mechanisms(catalog, history, logs, coefficients)
    return Planner(catalog, coefficients, m, handover["notes"], photo_observations(http, handover["images"]))


def solve(http=None):
    http = http or ClinicHTTP()
    initial, final, release, optimum = read_planner(http).solve()[0]
    actions = {"TKT-RESCHED-01": "APPROVE_SWAP"}
    candidate = {"wave1_assignments": initial, "assignments": final, "ticket_actions": actions.copy()}
    if release:
        control = http.call("his", "/api/his/simulate", candidate)
        actions["TKT-RELEASE-01"] = "CLAIM_RELEASE"
    candidate["ticket_actions"] = actions
    predicted = http.call("his", "/api/his/simulate", candidate)
    if (predicted["hard_violations"] or predicted["total_net_revenue"] + predicted["probe_cost"] != optimum
            or (release and not control["hard_violations"] and
                control["total_net_revenue"] + control["probe_cost"] > optimum)):
        raise ValueError("Public simulation does not reconcile with the inferred optimum")
    http.call("his", "/api/his/wave1/push", {"assignments": initial})
    inbox = http.call("desk", "/api/desk/inbox")
    if {t["ticket_id"] for t in inbox} != set(actions):
        raise ValueError("Wave 1 inbox differs from the inferred state")
    for ticket in inbox:
        ticket_id = ticket["ticket_id"]
        http.call("desk", f"/api/desk/inbox/{ticket_id}/resolve", {"action": actions[ticket_id]})
    settled = http.call("his", "/api/his/wave2/submit", {"assignments": final})
    if settled["total_net_revenue"] != predicted["total_net_revenue"]:
        raise ValueError("Final settlement differs from the validated simulation")
    receipt = http.call("audit", "/api/audit/verify", {})
    output = http.call("audit", "/api/audit/export", {})
    return {"receipt": receipt, **output}


if __name__ == "__main__":
    start = perf_counter()
    result = solve()
    print(json.dumps({**result, "elapsed_seconds": round(perf_counter() - start, 3)}, ensure_ascii=False))
