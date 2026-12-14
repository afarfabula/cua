# Health Camp Meal Plan

CUA task v0.2.0 simulates a five-day meal plan for four health-camp cohorts. It uses fictional intake data and internal scoring rules. The portals cover cohort records and feedback (8081), planning and procurement (8082), and quality control and exports (8083). Chromium CDP is available on 9222 in the container.

`environment/workspace_init/` contains the public rules shipped to `/workspace/`. The C99 engine exposes the canonical catalog and public standards through `--catalog`. SQLite stores drafts, immutable phase snapshots, and resource-level audit events. `tests/grade.py` verifies the selected snapshot and exports against the engine and trusted baseline database.

Build from the repository root with `docker build -t health-camp environment`. Run with ports 8081–8083 and 9222 mapped as needed. `/opt/services/reset.sh` restores the clean workspace and database. Run `solution/solve.sh` against the running portals for an exact solution and `tests/test.sh` inside the container for grading.

## Local verification

```sh
gcc -std=c99 -O2 -Wall -Wextra -Werror -s environment/engine/meal_engine.c -o environment/engine/meal_engine
/home/quyanyi/cua-test-venv/bin/python -m unittest discover -s tests -p "test_*.py" -v
```

The reference solver identifies the integer satisfaction model from the optional history API and uses dynamic programming to optimize a joint procurement plan and its feedback-dependent continuation.

The integration fixture starts all three Uvicorn apps on local TCP ports when listeners are permitted. In listener-restricted environments it runs the same HTTP cases through an in-process ASGI transport.
