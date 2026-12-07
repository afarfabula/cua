"""Shared FRAUD4 protocol, state transactions, and artifact schema."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = ROOT / "environment" / "seed"
DB_PATH = Path(os.environ.get("FRAUD_DB", ROOT / ".local" / "fraud.db"))
CLEAN_DB = Path(os.environ.get("FRAUD_CLEAN_DB", ROOT / ".local" / "clean.db"))
ENGINE_PATH = Path(os.environ.get("FRAUD_ENGINE", ROOT / ".local" /
                              ("fraud_engine.exe" if os.name == "nt" else "fraud_engine")))
OUTPUT_DIR = Path(os.environ.get("FRAUD_OUTPUT", ROOT / ".local" / "workspace" / "output"))
CHANNELS = ("EU_US_MICRO", "APAC_HIGH", "DIGITAL_GIFT", "SUB_RENEWAL")
VIP = "MERCH-VIP-GLOBAL"
GUARDS = ("bin_velocity_guard", "cross_channel_split_guard",
          "strict_3ds_device_lock", "token_whitelist_exempt")
STAGES = (10, 40, 100)
PROBE_FEE = 25000
MAX_PROBES = 4
JSON_NAME = "risk_policy.json"
CSV_NAME = "rollout_audit.csv"
CSV_HEADER = ("stage_percent", "traffic_slice_percent", "channel_id", "regime",
              "auto_block_score", "manual_review_floor", *GUARDS, "review_orders",
              "overflow_orders", "completed_legitimate", "lost_legitimate",
              "escaped_fraud", "review_cost_cents", "net_yield_cents")
QUEUE_KEYS = ("review_orders", "capacity", "overflow_orders", "review_cost_cents",
              "congestion_cost_cents", "overflow_loss_cents", "net_yield_cents")
CHANNEL_KEYS = (
    "legitimate_orders", "fraud_orders", "blocked_legitimate", "blocked_fraud",
    "grey_legitimate", "grey_fraud", "served_legitimate", "served_fraud",
    "review_rejected", "review_caught", "guard_abandoned", "guard_caught",
    "guard_bypassed", "completed_legitimate", "lost_legitimate", "escaped_fraud",
    "review_cost_cents", "net_yield_cents",
)
SCHEMA_VERSION = "FRAUD4-db-1"


class InfraError(RuntimeError):
    """Task infrastructure could not produce or verify reliable evidence."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def load_catalog():
    try:
        value = json.loads((SEED_DIR / "catalog.json").read_text(encoding="utf-8"))
        if value["version"] != "FRAUD4" or tuple(value["channels"]) != CHANNELS:
            raise ValueError("unexpected catalog version or channels")
        return value
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InfraError("Cannot load the FRAUD4 catalog") from exc


def identity(catalog):
    digest = hashlib.sha256(canonical(catalog).encode("utf-8")).hexdigest()
    return {"schema": SCHEMA_VERSION, "catalog_sha256": digest}


def valid_policy(policy):
    if not isinstance(policy, dict) or set(policy) != {
        "auto_block_score", "manual_review_floor", "joint_guards"
    }:
        return False
    b, r, guards = (policy["auto_block_score"], policy["manual_review_floor"],
                    policy["joint_guards"])
    return (type(b) is int and b in range(55, 96, 5) and type(r) is int
            and r in range(40, b + 1, 5) and isinstance(guards, dict)
            and set(guards) == set(GUARDS) and all(type(v) is bool for v in guards.values()))


def valid_plan(plan):
    return (isinstance(plan, dict) and set(plan) == set(CHANNELS)
            and all(valid_policy(plan[channel]) for channel in CHANNELS))


def policy_from_tuple(b, r, mask):
    return {"auto_block_score": b, "manual_review_floor": r,
            "joint_guards": {key: bool(mask & (1 << i)) for i, key in enumerate(GUARDS)}}


def policy_tuple(policy):
    return (policy["auto_block_score"], policy["manual_review_floor"],
            sum(1 << i for i, g in enumerate(GUARDS) if policy["joint_guards"][g]))


class Engine:
    def __init__(self, catalog, path=ENGINE_PATH):
        self.catalog = catalog
        self.path = path
        try:
            config = ["F4V2"]
            for portion, capacity in zip([*catalog["slices"], 100],
                                         [*catalog["capacity"], 600], strict=True):
                config.extend((portion, capacity))
            for channel in CHANNELS:
                c = catalog["channels"][channel]
                config.extend(c["legitimate"])
                config.extend(c["fraud"])
                money = c["economics"]
                config.extend(money[key] for key in ("margin_cents", "churn_cents",
                    "chargeback_cents", "issuer_dispute_fee_cents", "review_cents"))
                for key in ("review", "catch_rates", "friction_rates"):
                    config.extend(c[key])
                config.extend(c[key] for key in ("double_friction", "renewal_cliff",
                                                "split_synergy", "token_bypass",
                                                "base_friction", "wave_split_rate"))
                config.append(c.get("micro_token_relief", 0))
            for regime in range(1, len(catalog["regimes"])):
                for channel in CHANNELS:
                    config.extend(catalog["wave_additions"][str(regime)][channel])
            self.config = " ".join(map(str, config))
        except (KeyError, ValueError, TypeError) as exc:
            raise InfraError("Invalid FRAUD4 configuration") from exc

    def _run(self, commands):
        try:
            payload = self.config + "\n" + "\n".join(commands) + "\n"
            proc = subprocess.run([str(self.path)], input=payload, capture_output=True,
                                  encoding="ascii", check=True, timeout=10)
            return [list(map(int, line.split())) for line in proc.stdout.splitlines()]
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise InfraError("FRAUD4 engine execution failed") from exc

    def evaluate_many(self, items):
        commands = []
        for stage, regime, plan in items:
            if not valid_plan(plan):
                raise ValueError("invalid policy plan")
            values = [stage, regime]
            for channel in CHANNELS:
                values.extend(policy_tuple(plan[channel]))
            commands.append("E " + " ".join(map(str, values)))
        if not commands:
            return []
        lines = self._run(commands)
        if len(lines) != len(commands) * 5:
            raise InfraError("Malformed FRAUD4 result length")
        results = []
        names = self.catalog["regimes"]
        for i in range(0, len(lines), 5):
            header = lines[i]
            channels = lines[i + 1:i + 5]
            if len(header) != 8 or not 0 <= header[0] < len(names) or any(
                len(row) != 24 + len(CHANNEL_KEYS) for row in channels
            ):
                raise InfraError("Malformed FRAUD4 result")
            stage, regime, _ = items[i // 5]
            queue = dict(zip(QUEUE_KEYS, header[1:], strict=True))
            details = {}
            for name, row in zip(CHANNELS, channels, strict=True):
                c = dict(zip(CHANNEL_KEYS, row[24:], strict=True))
                c["review_orders"] = c["grey_legitimate"] + c["grey_fraud"]
                c["overflow_orders"] = c["review_orders"] - c["served_legitimate"] - c["served_fraud"]
                c["score_buckets"] = {"legitimate": row[:12], "fraud": row[12:24]}
                details[name] = c
            if (sum(c["review_orders"] for c in details.values()) != queue["review_orders"]
                or sum(c["overflow_orders"] for c in details.values()) != queue["overflow_orders"]
                or sum(c["review_cost_cents"] for c in details.values()) != queue["review_cost_cents"]
                or sum(c["net_yield_cents"] for c in details.values())
                    - queue["congestion_cost_cents"] - queue["overflow_loss_cents"]
                    != queue["net_yield_cents"]):
                raise InfraError("FRAUD4 result totals disagree")
            results.append({"regime": names[regime], "next_regime": names[header[0]],
                            "stage_percent": STAGES[stage] if stage < 3 else 100,
                            "traffic_slice_percent": self.catalog["slices"][stage] if stage < 3 else 100,
                            **queue, "channels": details})
        return results

    def evaluate(self, stage, regime, plan):
        return self.evaluate_many([(stage, regime, plan)])[0]

    def watch(self, stage, regime):
        lines = self._run([f"W {stage} {regime}"])
        if len(lines) != 4 or any(len(row) != 24 for row in lines):
            raise InfraError("Malformed FRAUD4 score watch")
        return {channel: {"legitimate": row[:12], "fraud": row[12:]}
                for channel, row in zip(CHANNELS, lines, strict=True)}


@contextmanager
def database(path=DB_PATH, *, write=False, create=False):
    path = Path(path).resolve()
    mode = "rwc" if create else ("rw" if write else "ro")
    db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def check_identity(db, catalog):
    row = db.execute("SELECT schema, catalog_sha256 FROM identity WHERE id=1").fetchone()
    if row is None or dict(row) != identity(catalog):
        raise InfraError("Database baseline identity mismatch")


def state(db):
    row = db.execute("SELECT * FROM live WHERE id=1").fetchone()
    if row is None:
        raise InfraError("Database live state is missing")
    result = dict(row)
    del result["id"]
    for key in ("draft", "vip"):
        result[key] = json.loads(result[key])
    return result


def stages(db):
    rows = db.execute("SELECT * FROM stages ORDER BY seq")
    return [dict(row) | {"policy": json.loads(row["policy"]),
                         "metrics": json.loads(row["metrics"])} for row in rows]


def audit_rows(db):
    rows = db.execute("SELECT * FROM audit ORDER BY id")
    return [dict(row) | {"payload": json.loads(row["payload"])} for row in rows]


def signoffs(db):
    rows = db.execute("SELECT * FROM signoffs ORDER BY id")
    return [dict(row) | {"snapshot": json.loads(row["snapshot"])} for row in rows]


def audit(db, kind, stage=0, channel=None, payload=None):
    db.execute("INSERT INTO audit(kind,stage,channel,payload) VALUES(?,?,?,?)",
               (kind, stage, channel, canonical(payload if payload is not None else {})))


def update_draft(db, updates):
    current = state(db)
    if VIP in updates:
        db.execute("UPDATE live SET vip_violated=1 WHERE id=1")
        audit(db, "protected_attempt", current["stage"], VIP)
        return False
    if current["stage"] == 100:
        raise ValueError("Full rollout already committed")
    if not updates or set(updates) - set(CHANNELS) or not all(map(valid_policy, updates.values())):
        raise ValueError("Supply complete valid policies for active channels")
    draft = current["draft"] | updates
    for channel, policy in updates.items():
        audit(db, "draft", current["stage"], channel,
              {"revision": current["revision"] + 1, "policy": policy})
    db.execute("UPDATE live SET draft=?, revision=revision+1 WHERE id=1", (canonical(draft),))
    return True


def probe(db, engine, revision=None):
    current = state(db)
    history = stages(db)
    if len(history) >= len(STAGES):
        raise ValueError("Full rollout already committed")
    if current["probes_used"] >= MAX_PROBES:
        raise ValueError("Shadow probe allowance exhausted")
    if revision is not None and revision != current["revision"]:
        raise ValueError("Draft revision changed")
    metrics = engine.evaluate(len(history), current["regime"], current["draft"])
    db.execute("UPDATE live SET probes_used=probes_used+1 WHERE id=1")
    audit(db, "probe", STAGES[len(history)], payload={"revision": current["revision"],
          "policy": current["draft"], "metrics": metrics})
    return metrics, current["probes_used"] + 1


def rollout(db, engine, stage, revision=None):
    current = state(db)
    history = stages(db)
    i = len(history)
    if i >= len(STAGES) or type(stage) is not int or stage != STAGES[i]:
        raise ValueError("Commit the next rollout stage in sequence")
    if revision is not None and revision != current["revision"]:
        raise ValueError("Draft revision changed")
    metrics = engine.evaluate(i, current["regime"], current["draft"])
    next_index = engine.catalog["regimes"].index(metrics["next_regime"])
    db.execute("INSERT INTO stages VALUES(?,?,?,?,?)",
               (i + 1, stage, current["regime"], canonical(current["draft"]), canonical(metrics)))
    db.execute("UPDATE live SET stage=?, regime=? WHERE id=1", (stage, next_index))
    audit(db, "rollout", stage, payload={"revision": current["revision"],
          "policy": current["draft"], "metrics": metrics})
    return metrics


def public_metrics(metrics):
    # The prospective outcome is released as an observed shift after commitment.
    return {key: value for key, value in metrics.items() if key != "next_regime"}


def signoff_snapshot(stage_row, metrics):
    return {"stage_percent": stage_row["stage"], "policies": stage_row["policy"],
            "metrics": public_metrics(metrics)}


def record_signoff(db):
    history = stages(db)
    if not history or history[-1]["stage"] != 100:
        raise ValueError("Sign-off opens after full rollout")
    latest = history[-1]
    snapshot = signoff_snapshot(latest, latest["metrics"])
    cursor = db.execute("INSERT INTO signoffs(snapshot) VALUES(?)", (canonical(snapshot),))
    audit(db, "signoff", 100, payload={"signoff_id": cursor.lastrowid})
    return cursor.lastrowid, snapshot


def net_total(metrics, probes):
    return sum(x["net_yield_cents"] for x in metrics) - probes * PROBE_FEE


def artifact_values(history, metrics, current):
    latest = history[-1]
    doc = {"schema_version": "1.0", "stage_percent": latest["stage"],
           "policies": latest["policy"], "protected_channel": current["vip"],
           "channel_summary": metrics[-1]["channels"],
           "net_yield_cents": net_total(metrics, current["probes_used"])}
    csv_rows = []
    for row, item in zip(history, metrics, strict=True):
        for channel in CHANNELS:
            p = row["policy"][channel]
            c = item["channels"][channel]
            csv_rows.append([
                row["stage"], item["traffic_slice_percent"], channel, item["regime"],
                p["auto_block_score"], p["manual_review_floor"],
                *(int(p["joint_guards"][g]) for g in GUARDS), c["review_orders"],
                c["overflow_orders"], c["completed_legitimate"], c["lost_legitimate"],
                c["escaped_fraud"], c["review_cost_cents"], c["net_yield_cents"],
            ])
    return doc, csv_rows


def atomic_text(path, body):
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False)
    name = Path(handle.name)
    try:
        with handle:
            handle.write(body)
            handle.flush()
            if os.chmod in os.supports_fd:
                os.replace(name, path)
                # Apply permissions to the published inode without following a substituted path.
                os.chmod(handle.fileno(), 0o644)
                return
        os.replace(name, path)
        os.chmod(path, 0o644)
    finally:
        name.unlink(missing_ok=True)


def write_artifacts(output, doc, rows):
    output = Path(output)
    if output.is_symlink() or not output.is_dir():
        raise ValueError("Output must be a regular workspace directory")
    csv_body = io.StringIO(newline="")
    writer = csv.writer(csv_body, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    writer.writerows(rows)
    atomic_text(output / JSON_NAME, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    atomic_text(output / CSV_NAME, csv_body.getvalue())
