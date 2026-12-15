# Health Camp Meal Plan

CUA task v0.3.0 simulates a five-day meal plan for four health-camp cohorts. It uses fictional intake data and internal scoring rules. The portals cover cohort records and feedback (8081), planning and procurement (8082), and quality control and exports (8083). Chromium CDP is available on 9222 in the container.

`environment/workspace_init/` contains the public rules shipped to `/workspace/`. The C99 engine exposes the canonical catalog and public standards through `--catalog`. SQLite stores drafts, immutable phase snapshots, and resource-level audit events. `tests/grade.py` verifies the selected snapshot and exports against the engine and trusted baseline database.

Build from the repository root with `docker build -t health-camp environment`. Run with ports 8081–8083 and 9222 mapped as needed. `/opt/services/reset.sh` restores the clean workspace and database. Run `solution/solve.sh` against the running portals for an exact solution and `tests/test.sh` inside the container for grading.

## Local verification

```sh
python -m unittest discover -s tests -v
```

The reference solver fits satisfaction scores and feedback from the optional history API. It searches for a menu under shared kitchen congestion and certifies its score with a quota-aware upper bound.

The integration fixture starts all three Uvicorn apps on local TCP ports when listeners are permitted. In listener-restricted environments it runs the same HTTP cases through an in-process ASGI transport.

To regenerate the 30 historical records, build the C99 engine with GCC and run `python environment/seed/generate_history.py PATH_TO_MEAL_ENGINE`. The generator uses a fixed seed and scores each selected menu with the binary.

## Satisfaction and grading

The targets are GRP-GLU >= 2545, GRP-GOUT >= 2454, GRP-SLIM >= 2582, GRP-PREG >= 2667, and TOTAL >= 10325 points. C1–C9 each weigh 0.02, C10–C13 each weigh 0.16, and C14 weighs 0.18. The verifier adds the weights of the passed checkpoints and rounds to four decimal places. See the [checkpoint definitions](verifier-checkpoints.md).
