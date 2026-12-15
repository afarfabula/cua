# FRAUD4 cross-border rollout

The v0.6.0 rubric for `risk-ops/crossborder-fraud-rollout` measures a Black Friday fraud response on four acquiring channels. Decisions take effect over three irreversible stages. Each stage settles legitimate orders, fraud, human review, and shared queue delays in integer USD cents before the syndicate advances to its next state.

The 13 historical replays expose guard interactions through differences in order counts. C6 allows up to $4,800.00 in combined review, congestion, and overflow costs. C12 checks pre-rollout vault reads. C13 checks monitor reads at all three stages. All 13 checkpoints contribute independently to the score. The operational and evidence checks contribute 0.15 in total, and the five yield checks contribute 0.85. The two largest weights are APAC_HIGH (0.25) and portfolio yield (0.23).

The Gift channel must yield at least 10,920,000 cents ($109,200.00), and the Renewal channel must yield at least 9,490,000 cents ($94,900.00). The top ten certified policies and all three strong alternatives earn full credit. The archived `qwen4-r2/run-1` replay earns 0.2200. [Calibration and margins](solution/OPTIMALITY.md#scoring-margins-and-regressions)

| Path | Responsibility |
| --- | --- |
| `environment/engine/` | Deterministic C99 score routing, review settlement, and syndicate transitions |
| `environment/seed/` | Cohorts, historical evidence, private calibration anchors, initialization, and chart rendering |
| `environment/services/` | Authenticated portals, shared SQLite ledger, charts, and export |
| `environment/workspace_init/` | Operator runbook, schemas, and marked obsolete drill |
| `solution/` | Public HTTP reference solver and private optimality notes |
| `tests/` | Replay-based verifier, live HTTP tests, and calibration fixtures |

## Build and run

```bash
docker build -f environment/Dockerfile -t fraud4 environment
docker run --rm --name fraud4 -p 8081:8081 -p 8082:8082 -p 8083:8083 fraud4
```

Use the shared `risk_ops` login with `BlackFriday!2026`. Port 8081 hosts incidents, issuer bulletins, historical replays, and charts. Port 8082 hosts policy drafts, shadow probes, and rollout. Port 8083 hosts telemetry, sign-off, and export. For a clean scenario, run `docker exec fraud4 /usr/local/bin/reset.sh`.

## Windows verification

Use GCC in PATH and a Python environment with FastAPI, Uvicorn, Pillow, and NumPy. The test suite compiles the engine in a temporary directory.

```powershell
$testDeps = Join-Path $env:TEMP 'gpu-cluster-v072-test-python'
if (Test-Path $testDeps) { $env:PYTHONPATH = $testDeps }
python -m unittest discover -s tests -v
```

The HTTP tests launch and stop all three portals against fresh databases. Use `bash solution/solve.sh` against a running clean instance. Use `bash tests/test.sh` to grade the session and write verifier logs.

- [Operator runbook](environment/workspace_init/README.md)
- [Rubric](rubric.json) and [verifier checkpoints](verifier-checkpoints.md)
- [Calibration and optimality](solution/OPTIMALITY.md)
