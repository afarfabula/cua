# 工业园区微电网日前调度

Harbor CUA task `grid-dispatch/microgrid-peak-bidding` v0.3.0. EMS, exchange, and finance share a SQLite database. The native engine is built separately and the runtime receives its stripped executable. Each live clearing creates an immutable audit event. Both the exchange and finance portals display the seven-day historical tape.

## Run locally with Docker

```sh
docker build -t grid-peak-bidding ./environment
docker run --rm --name grid-peak-bidding \
  -p 127.0.0.1:8081:8081 -p 127.0.0.1:8082:8082 -p 127.0.0.1:8083:8083 \
  -v "$PWD/solution:/solution:ro" -v "$PWD/tests:/tests:ro" grid-peak-bidding
```

Open ports 8081, 8082, and 8083 for the EMS, exchange, and finance dashboards. The agent-facing copy of the operating instructions is installed under `/workspace/`. For a reference run and grade, execute:

```sh
docker exec grid-peak-bidding sh /solution/solve.sh
docker exec grid-peak-bidding sh /tests/test.sh
```

The verifier writes `/logs/verifier/reward.txt` and `grading.json`. `/usr/local/bin/reset.sh` restores the initial ledger, dispatch, exchange state, workspace docs, and empty delivery directory inside the container. `EMS_URL`, `EXCHANGE_URL`, and `FINANCE_URL` override the reference solver's portal URLs.

## Maintainer checks

The verifier scores 13 binary checkpoints, C1–C13, using `Reward = round(sum(w_i * pass_i), 4)`. Each passing checkpoint earns its full weight. The weights sum to 1.00, and the largest is 0.25. The formula has no score multipliers or power curves. The scoring anchors are `C_star = 153225.20016` and `C_naive = 155790.77232`. [Rubric and calibration targets](rubric.json) · [Checkpoint evidence and implementation](verifier-checkpoints.md)

Run from the repository root with Python 3.11+ and the four Python packages pinned in the Dockerfile. The calibration suite compiles the C engine with GCC when available and exercises the portals and grader against fresh temporary databases. Set `SIM_ENGINE_BIN` to a prebuilt native executable to run without a local compiler.

```sh
python -m unittest discover -s tests -p 'test_*.py'
```
