# Health Camp Meal Plan

CUA task v0.1.0 simulates a five-day meal plan for four health-camp cohorts. It uses fictional intake data and internal scoring rules. The portals cover cohort records and feedback (8081), planning and procurement (8082), and quality control and exports (8083). Chromium CDP is available on 9222 in the container.

`environment/workspace_init/` contains the public rules shipped to `/workspace/`. The C99 engine exposes the canonical catalog and scoring constants through `--catalog`. SQLite stores drafts, immutable phase snapshots, and resource-level audit events. `tests/grade.py` verifies the selected snapshot and exports against the engine and trusted baseline database.

Build from the repository root with `docker build -f environment/Dockerfile -t health-camp .`. Run with ports 8081–8083 and 9222 mapped as needed. `/opt/services/reset.sh` restores the clean workspace and database. Run `solution/solve.sh` against the running portals for an exact solution and `tests/test.sh` inside the container for grading.

## Local verification

```sh
/home/quyanyi/cua-test-venv/bin/python environment/seed/generate_charts.py
gcc -std=c99 -O2 -Wall -Wextra -Werror -s environment/engine/meal_engine.c -o environment/engine/meal_engine
/home/quyanyi/cua-test-venv/bin/python -m unittest discover -s tests -p "test_*.py" -v
```

The exact score is 1808 per cohort and 7232 for the camp. Public targets are 1768 per cohort and 7162 for the camp. The solver enumerates daily candidates that can meet every additive upper bound, then certifies a compatible five-day plan under the shared quotas, locked feedback, and all hard constraints.

The integration fixture starts all three Uvicorn apps on local TCP ports when listeners are permitted. In listener-restricted environments it runs the same HTTP cases through an in-process ASGI transport.
