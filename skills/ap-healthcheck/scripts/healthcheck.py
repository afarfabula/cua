#!/usr/bin/env python3
"""Harbor AP 评测 job 网关健康监控。

统计模型代理（proxy-hub）日志里的结构化事件，输出：
- 交互轮数（upstream.call.finished 次数）
- 网关返回码分布（200/429/500/401 等）
- 重试退避与终态失败事件
- 最新一次交互距今多久
- 健康判定：40 分钟（可调）无完成交互判 STALLED，建议取消作业

用法：
  ap-healthcheck                     # 自动找最新 group，打一次快照
  ap-healthcheck --watch             # 持续监控，刷新日志
  ap-healthcheck --job <job-id>      # 指定 job
  ap-healthcheck --group <group-id>  # 指定 group
"""

import argparse
import datetime
import json
import pathlib
import sys
import time
from collections import Counter, deque

TASK_EVAL_SCRIPTS = pathlib.Path("/root/.claude/skills/task-eval/scripts")
AP_GROUPS_ROOT = pathlib.Path("/workspace/task/jobs/ap_groups")
DEFAULT_LOG = pathlib.Path("/root/.output/ap_healthcheck.log")
STALL_MIN_DEFAULT = 40
HEARTBEAT_KEEP = 30


def build_client():
    sys.path.insert(0, str(TASK_EVAL_SCRIPTS))
    from ap_runner import (AP_AGENTHUB_REF, AP_API_KEY, AP_BASE_URL,
                            AP_PROFILE_OPENAI, common_ap_settings)
    from ap_client import APIClient, Config

    common = common_ap_settings(__import__("os").environ, AP_PROFILE_OPENAI)
    return APIClient(Config(
        base_url=common["base_url"] if common else AP_BASE_URL,
        headers={"X-Cluster": common["cluster"] if common else None,
                 "X-API-Key": common["api_key"] if common else AP_API_KEY},
        agenthub_ref=common["agenthub_ref"] if common else AP_AGENTHUB_REF,
    ))


def latest_group():
    best = None
    for path in AP_GROUPS_ROOT.glob("r*/ap_group.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for provider, info in (data.get("groups") or {}).items():
            started = info.get("started_at") or ""
            if best is None or started > best[0]:
                best = (started, info.get("group_id"), provider,
                        info.get("model"), data.get("round"), info.get("finished_at"))
    if best is None:
        raise SystemExit("ERROR: ap_groups 下没有可用 group 记录")
    return {"group_id": best[1], "provider": best[2], "model": best[3],
            "round": best[4], "started_at": best[5], "finished_at": best[5]}


def resolve_job(client, args):
    if args.job:
        return args.job, {"provider": "-", "model": "-", "round": "-",
                          "started_at": "", "group_id": args.group or "-"}
    group = args.group or latest_group()["group_id"]
    jobs = client.list_group_jobs(group).get("jobs") or []
    if not jobs:
        raise SystemExit(f"ERROR: group {group} 下没有 job")
    info = latest_group() if not args.group else {"provider": "-", "model": "-",
                                                  "round": "-", "started_at": ""}
    return jobs[0]["job_id"], info


def fetch_events(client, job_id):
    events = []
    offset = 0
    while True:
        page = client.get_job_logs(job_id, container="proxy-hub", offset=offset, limit=500)
        logs = page.get("logs") or []
        if not logs:
            break
        for line in logs:
            content = str(line.get("content", ""))
            if '"log_source"' in content and '"step"' in content:
                try:
                    events.append((str(line.get("timestamp", ""))[:19], json.loads(content)))
                except ValueError:
                    continue
        nxt = page.get("next_offset")
        if not nxt or nxt <= offset:
            break
        offset = nxt
    return events


def parse_ts(text):
    try:
        return datetime.datetime.fromisoformat(text)
    except ValueError:
        return None


def analyze(events, now, stall_min):
    finished = [ts for ts, u in events if u.get("step") == "upstream.call.finished"]
    codes = Counter(str(u.get("code")) for _, u in events if u.get("code"))
    retries = [(ts, u) for ts, u in events if u.get("step") == "native_stream_retry"]
    finals = [(ts, u) for ts, u in events if u.get("step") == "upstream_error_final"]

    last_finished = parse_ts(finished[-1]) if finished else None
    since_last = (now - last_finished).total_seconds() if last_finished else None

    gaps = []
    for a, b in zip(finished, finished[1:]):
        ta, tb = parse_ts(a), parse_ts(b)
        if ta and tb:
            gaps.append((tb - ta).total_seconds())
    cadence = ""
    if gaps:
        gaps.sort()
        mean = sum(gaps) / len(gaps)
        median = gaps[len(gaps) // 2]
        cadence = f"mean={mean:.0f}s median={median:.0f}s max={gaps[-1]:.0f}s"

    if not finished:
        verdict = "NO_CALLS_YET"
    elif since_last is not None and since_last > stall_min * 60:
        verdict = f"STALLED（>{stall_min} 分钟无完成交互，建议取消作业）"
    elif len(finals) > len(finished):
        verdict = "FAILING（终态失败多于完成交互，多为凭证/授权错误）"
    else:
        verdict = "HEALTHY"

    return {
        "finished": finished, "codes": codes, "retries": retries, "finals": finals,
        "last_finished": last_finished, "since_last": since_last,
        "cadence": cadence, "verdict": verdict,
    }


def fmt_since(seconds):
    if seconds is None:
        return "尚无"
    if seconds < 90:
        return f"{seconds:.0f} 秒前"
    if seconds < 5400:
        return f"{seconds / 60:.1f} 分钟前"
    return f"{seconds / 3600:.1f} 小时前"


def snapshot(job_id, meta, client, stall_min):
    now = datetime.datetime.now()
    job = {}
    try:
        job = client.get_job(job_id) or {}
    except Exception as exc:
        return f"ERROR: 查询 job 失败：{exc}", "ERROR"
    if meta.get("group_id", "-") in (None, "", "-"):
        meta = dict(meta)
        meta["group_id"] = job.get("group_id") or "-"
    events = fetch_events(client, job_id)
    stats = analyze(events, now, stall_min)

    started = meta.get("started_at") or ""
    uptime = ""
    if started[:19]:
        st = parse_ts(started[:19].replace("Z", "").replace("T", "T"))
        if st:
            uptime = f"{(now - st).total_seconds() / 60:.0f} 分钟"
    created = job.get("created_at") or ""
    if not uptime and created[:16]:
        ct = parse_ts(created)
        if ct:
            uptime = f"{(now - ct).total_seconds() / 60:.0f} 分钟"

    lines = []
    lines.append(f"job: {job_id}")
    lines.append(f"group: {meta.get('group_id', '-')} | round: {meta.get('round', '-')} "
                 f"| provider: {meta.get('provider', '-')} | model: {meta.get('model', '-')}")
    lines.append(f"AP job 状态: {job.get('status', '?')} | 已运行: {uptime or '?'}")
    lines.append(f"交互完成轮数: {len(stats['finished'])} | 网关返回码: "
                 + " ".join(f"{k}×{v}" for k, v in sorted(stats['codes'].items())))
    lines.append(f"重试退避事件: {len(stats['retries'])} | 终态失败: {len(stats['finals'])}")
    last_at = stats['last_finished'].strftime('%H:%M:%S') if stats['last_finished'] else "-"
    lines.append(f"最新一次交互: {fmt_since(stats['since_last'])}（{last_at}）")
    if stats['cadence']:
        lines.append(f"调用间隔: {stats['cadence']}")
    lines.append(f"判定: {stats['verdict']}")
    return "\n".join(lines), stats["verdict"]


def heartbeat(stats):
    last = fmt_since(stats['since_last']) if stats else "-"
    rounds = len(stats['finished']) if stats else 0
    errors = len(stats['retries']) + len(stats['finals']) if stats else 0
    ok = stats['codes'].get('200', 0) if stats else 0
    verdict = stats['verdict'].split("（")[0] if stats else "-"
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    return f"{ts} 交互{rounds}轮 200×{ok} 错误×{errors} 最新交互{last} [{verdict}]"


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", help="指定 job id")
    parser.add_argument("--group", help="指定 group id")
    parser.add_argument("--watch", action="store_true", help="持续监控模式")
    parser.add_argument("--interval", type=float, default=60, help="刷新间隔秒数，默认 60")
    parser.add_argument("--log", type=pathlib.Path, default=DEFAULT_LOG,
                        help=f"监控日志路径，默认 {DEFAULT_LOG}")
    parser.add_argument("--stall-min", type=int, default=STALL_MIN_DEFAULT,
                        help=f"无完成交互判卡死的分钟数，默认 {STALL_MIN_DEFAULT}")
    args = parser.parse_args()

    client = build_client()
    job_id, meta = resolve_job(client, args)
    print(f"监控目标: {job_id}（provider={meta.get('provider')} round={meta.get('round')}）")

    history = deque(maxlen=HEARTBEAT_KEEP)
    while True:
        text, _ = snapshot(job_id, meta, client, args.stall_min)
        try:
            events = fetch_events(client, job_id)
            stats = analyze(events, datetime.datetime.now(), args.stall_min)
        except Exception:
            stats = None
        history.append(heartbeat(stats))
        block = [f"===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====", text, "",
                 "---- 历史心跳 ----", *history]
        args.log.parent.mkdir(parents=True, exist_ok=True)
        args.log.write_text("\n".join(block) + "\n", encoding="utf-8")
        print(heartbeat(stats), flush=True)
        if not args.watch:
            print(text)
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
