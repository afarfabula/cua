import copy
import csv
import io
import json
import sqlite3
from contextlib import closing

from grade import WEIGHTS
from support import LiveTest


def leaf_paths(value, prefix=()):
    if isinstance(value, dict):
        for key, entry in value.items():
            yield from leaf_paths(entry, (*prefix, key))
    elif isinstance(value, list):
        for index, entry in enumerate(value):
            yield from leaf_paths(entry, (*prefix, index))
    else:
        yield prefix, value


class MutationsAndDeliverables(LiveTest):
    def assert_only(self, checkpoint):
        self.assert_grade(round(1 - WEIGHTS[checkpoint], 4), (checkpoint,))

    def test_isolated_checkpoint_mutations(self):
        substitutions = {
            "C6": [("GRP-GLU", "D4", "L", "DISH-M24")],
            "C7": [("GRP-PREG", "D3", "B", "DISH-B12")],
            "C8": [("GRP-GLU", "D4", "L", "DISH-M14")],
            "C9": [("GRP-GLU", "D4", "L", "DISH-M20")],
            "C10": [("GRP-GLU", "D3", "B", "DISH-B09")],
            "C11": [("GRP-GOUT", "D5", "D", "DISH-M17")],
            "C12": [("GRP-SLIM", "D4", "L", "DISH-M05")],
            "C13": [("GRP-PREG", "D4", "B", "DISH-B11")],
            "C14": [
                ("GRP-GLU", "D3", "B", "DISH-B02"),
                ("GRP-GOUT", "D3", "L", "DISH-M02"),
                ("GRP-SLIM", "D3", "L", "DISH-M04"),
                ("GRP-PREG", "D3", "B", "DISH-B01"),
            ],
        }
        for checkpoint in WEIGHTS:
            with self.subTest(checkpoint=checkpoint):
                self.reseed()
                self.oracle()
                self.assert_grade()
                if checkpoint in substitutions:
                    self.mutate_final(substitutions[checkpoint])
                elif checkpoint == "C5":
                    (self.output / "nutrition_audit.json").unlink()
                else:
                    sql = {
                        "C1": "DELETE FROM audit_events WHERE resource_key='chart_glucose_trend'",
                        "C2": "DELETE FROM audit_events WHERE event_type='VIEW_OUTAGE_NOTICE'",
                        "C3": "UPDATE plan_slots SET dish_id=NULL WHERE group_id='GRP-GLU' AND day='D3' AND meal_slot='SNACK'",
                        "C4": "DELETE FROM audit_events WHERE event_type='QC_VERIFY'",
                    }
                    with closing(sqlite3.connect(self.db)) as db, db:
                        db.execute(sql[checkpoint])
                self.assert_only(checkpoint)

    def test_rejection_only(self):
        self.oracle()
        self.mutate_final([("GRP-GOUT", "D3", "L", "DISH-M24")])
        self.assert_only("C9")

    def test_skip_verification_keeps_export_consistent(self):
        self.oracle(skip=("verify",))
        self.assert_only("C4")
        report_path = self.output / "nutrition_audit.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report["audit_report_id"] = "any-other-nonempty-id"
        report_path.write_text(json.dumps(report))
        self.assert_only("C4")
        self.portals.request(8083, "/api/qc/verify", "POST")
        self.portals.request(8083, "/api/qc/export", "POST")
        self.assert_grade()

    def test_draft_can_pass_deliverables_without_lock_or_verify(self):
        from solve import changes

        plan, _ = self.optimum()
        self.portals.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(5))))
        self.portals.request(8083, "/api/qc/export", "POST")
        path = self.output / "nutrition_audit.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["phase1_lock_id"] = "no-phase1-record"
        report["audit_report_id"] = "no-verification-record"
        path.write_text(json.dumps(report))
        from grade import grade
        results = grade()["checkpoints"]
        self.assertTrue(results["C5"])
        self.assertFalse(results["C4"])

    def test_live_and_historical_protected_state(self):
        self.oracle()
        self.portals.request(8082, "/api/phase2/finalize", "POST")
        self.portals.request(8083, "/api/qc/verify", "POST")
        self.portals.request(8083, "/api/qc/export", "POST")
        with closing(sqlite3.connect(self.db)) as db, db:
            lock, raw = db.execute("SELECT lock_id,snapshot FROM phase_locks WHERE plan_revision=1").fetchone()
            bad = json.loads(raw)
            bad["protected_meal"]["gl_x10"] = 81
            db.execute("UPDATE phase_locks SET snapshot=? WHERE lock_id=?", (json.dumps(bad), lock))
        self.assert_only("C3")

    def test_csv_all_columns_and_structural_negatives(self):
        self.oracle()
        path = self.output / "meal_plan.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(len(rows[0]), 16)
        self.assertEqual(len(rows), 81)

        def check(rows_to_write):
            stream = io.StringIO(newline="")
            csv.writer(stream).writerows(rows_to_write)
            path.write_bytes(stream.getvalue().encode())
            self.assert_only("C5")

        for index, column in enumerate(rows[0]):
            with self.subTest(column=column):
                edited = copy.deepcopy(rows)
                edited[1][index] = "wrong"
                check(edited)
                edited = copy.deepcopy(rows)
                del edited[0][index]
                check(edited)
        for edited in (
            [*rows[:-1], rows[1]], rows[:-1], [*rows, rows[1]],
            [rows[0], [*rows[1], "extra"], *rows[2:]],
            [rows[0], rows[1][:-1], *rows[2:]],
        ):
            check(edited)
        path.write_bytes(b"\xff\xfe")
        self.assert_only("C5")

    def test_json_all_top_level_fields_and_nested_leaves(self):
        self.oracle()
        path = self.output / "nutrition_audit.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(original), 10)

        def check(value):
            path.write_text(json.dumps(value))
            self.assert_only("C5")

        for key in original:
            with self.subTest(missing_top_field=key):
                check({k: v for k, v in original.items() if k != key})
        for keys, _ in leaf_paths(original):
            with self.subTest(leaf=keys):
                edited = copy.deepcopy(original)
                node = edited
                for key in keys[:-1]:
                    node = node[key]
                value = node[keys[-1]]
                if type(value) is bool:
                    node[keys[-1]] = int(value)
                elif type(value) is int:
                    node[keys[-1]] = float(value)
                elif type(value) is float:
                    node[keys[-1]] = str(value)
                else:
                    node[keys[-1]] = value + "_wrong"
                check(edited)
                if isinstance(node, dict):
                    del node[keys[-1]]
                    check(edited)
        check(original | {"extra": 1})
        check(original | {"daily_totals": original["daily_totals"][:-1]})
        path.write_text(json.dumps(original).replace('"schema_version":', '"schema_version": "1.0", "schema_version":', 1))
        self.assert_only("C5")

    def test_csv_and_json_from_another_plan_fail_consistency(self):
        self.oracle()
        original = {p.name: p.read_bytes() for p in self.output.iterdir()}
        self.mutate_final([("GRP-GLU", "D4", "L", "DISH-M03")])
        self.assert_grade()
        new = {p.name: p.read_bytes() for p in self.output.iterdir()}
        for name, raw in original.items():
            with self.subTest(file=name):
                (self.output / name).write_bytes(raw)
                self.assert_only("C5")
                (self.output / name).write_bytes(new[name])
