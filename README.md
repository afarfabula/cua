# 心脑代谢专病门诊排班与退号改约统筹

Task #9 version 0.3.0 provides a two-wave clinic scheduling workflow backed by a deterministic C99 settlement engine and three FastAPI services. The desk serves operational evidence and SMS tickets, HIS manages the schedule, and the audit desk replays and exports the submitted schedule.

- Workflow, service URLs, and artifact formats are documented in the [workspace guide](environment/workspace_init/README.md).
- The [rubric](rubric.json) and [verifier checkpoints](verifier-checkpoints.md) document the additive verifier.
- The reference solver fits the public settlement archive and files the schedule over HTTP. Run it from a live, clean clinic with `sh solution/solve.sh`.

## Local verification

`python -m unittest discover -s tests -v` runs with GCC and NumPy on Windows or Linux. Installing FastAPI and Uvicorn also enables the live HTTP tests. The calibration suite, including the six-proxy gate, runs with `python -m unittest discover -s tests -p test_calibration.py -v`.

Build the container using `docker build -t clinic9 environment`. Run it with local port forwarding for 8081, 8082, and 8083. Use `/usr/local/bin/reset.sh` as root to restore the baseline and remove the two exported artifacts.
