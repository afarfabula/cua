"""Public settlement observations and SMS incident reviews."""
from archive_data import OBSERVATIONS
from catalog import DOCTORS, PATIENTS, SESSIONS
from engine import public_result, run

_ARCHIVE_LOOKUP = {
    9: "含较短的半日超时，三个专病组分别结算。",
    10: "较重的超时候诊，涉及不同候诊敏感分组。",
    11: "单个心脑跨科对同步接诊。另有同时段对照组。",
    12: "心代谢、神经代谢组同步接诊。另有同时段对照组。",
    13: "三组首诊与随访由不同专家衔接。",
    14: "连轴接诊后的下午退号，同正常工作量诊次对照。",
}


def build_history(executable=None):
    history = []
    for i, (roster, overrides) in enumerate(OBSERVATIONS, 1):
        assignments = dict(item.split(":") for item in roster.split())
        sessions = [dict(s, base_minutes=overrides.get(s["session_id"], s["base_minutes"])) for s in SESSIONS]
        replay = run(final=assignments, mode="archive", catalog=(DOCTORS, sessions, PATIENTS),
                     executable=executable)
        if replay["violations"]:
            raise ValueError(f"Invalid archived assignments for HIST-{i:02}")
        summary = public_result(replay)
        del summary["hard_violations"]
        history.append({
            "id": f"HIST-{i:02}", "assignments": assignments, "sessions": sessions,
            "note": _ARCHIVE_LOOKUP.get(i, "按当周登记组结算。无额外履约奖励或运营损失。"),
            **summary,
        })
    return history


SMS_LOGS = [
    {"id": "SMS-LOG-1", "case": "stacked", "wave1_assignments": {"P02": "D1_AM", "P07": "D1_PM"},
     "backlash_count": 1, "stacked_wave1_cohorts": 2, "wave1_overflow": False,
     "affected_session": "D1_AM", "capacity_delta": -1, "cancel_loss": 960,
     "text": "同一专家两组首轮短信，即使分别安排上下午、均无超时，也触发一张退号通知单。"
             "按含固定号的问诊分钟数取较重半日减一组容量，等量时取上午。"},
    {"id": "SMS-LOG-2", "case": "overflow", "wave1_assignments": {"P01": "D5_AM", "P02": "D5_AM"},
     "backlash_count": 1, "stacked_wave1_cohorts": 2, "wave1_overflow": True,
     "affected_session": "D5_AM", "capacity_delta": -1, "cancel_loss": 960,
     "text": "首轮某半日已超时也触发退号单。同一医生两条规则同时触发时只计一次。"
             "折损记给较重半日最后一组（按组号），该半日无首轮组时取该专家首轮最后一组。"},
    {"id": "SMS-LOG-3", "case": "hub_occupied", "hub_session": "D5_PM",
     "backlash_count": 0, "hub_wave1_count": 1, "hub_pm_occupied": True,
     "release_generated": False, "text": "首轮分散，无退号单，但 D5 下午有首轮组，候补释放单未生成。"},
    {"id": "SMS-LOG-4", "case": "release", "hub_session": "D5_PM", "hub_wave1_count": 1,
     "hub_pm_occupied": False, "backlash_count": 0, "release_generated": True,
     "ticket_id": "TKT-RELEASE-01", "action": "CLAIM_RELEASE", "slot_delta": 1, "minutes_delta": 45,
     "text": "全周首轮无退号，D5 首轮至多一组且下午为空。认领候补释放单可给 D5 下午加一组和 45 分钟。"},
    {"id": "SMS-LOG-5", "case": "keep", "ticket_id": "TKT-RESCHED-01", "patient_group_id": "P14",
     "action": "KEEP_FIXED", "relocation_unlocked": False, "cancel_loss": 280,
     "text": "首轮推送后固定生成 P14 改约单。保持原号会保留首轮时段，患者不便折损 280。"},
    {"id": "SMS-LOG-6", "case": "approve", "ticket_id": "TKT-RESCHED-01", "patient_group_id": "P14",
     "action": "APPROVE_SWAP", "relocation_unlocked": True, "cancel_loss": 0,
     "text": "批准改约后，仅该组在第二轮可换专家或时段。该周 P14 从 D2 上午改至 D3 下午，"
             "与安排在 D1 下午的 P04 同半日接诊，并免除保持原号的不便折损。可按需保留原号。"},
]
