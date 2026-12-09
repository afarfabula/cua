"""Public roster, clinic sessions and handover material for the scheduling week."""

TRACKS = ("CARDIO", "NEURO", "METAB")
FEATURES = ("proc_depth", "comm_patience", "speed_rate", "mdt_coord", "followup_rigor")
HALVES = ("AM", "PM")
MDT = ("MDT-CN", "MDT-CM", "MDT-NM")
CONTINUITY = ("CONT-C", "CONT-N", "CONT-M")

DOCTORS = [
    {"doctor_id": f"D{i}", "name": name, "title": title, "department": department,
     "home_track": track, "room_no": room, **dict(zip(FEATURES, profile))}
    for i, (name, title, department, track, room, profile) in enumerate((
        ("周明远", "主任", "心内科", "CARDIO", "308", (6, 3, 7, 8, 7)),
        ("林致远", "副主任", "心内科", "CARDIO", "302", (4, 8, 4, 6, 4)),
        ("沈清河", "主任", "神经内科", "NEURO", "401", (5, 8, 5, 8, 5)),
        ("许婉宁", "副主任", "神经内科", "NEURO", "405", (5, 3, 8, 7, 4)),
        ("顾承泽", "主任", "内分泌代谢科", "METAB", "502", (3, 5, 4, 8, 6)),
        ("唐若琳", "副主任", "内分泌代谢科", "METAB", "506", (6, 4, 3, 8, 5)),
    ), 1)
]

SESSIONS = [
    {"session_id": f"D{i // 2 + 1}_{HALVES[i % 2]}", "doctor_id": f"D{i // 2 + 1}",
     "half_day": HALVES[i % 2], "session_cap": 3 if i == 3 else 2, "base_minutes": minutes}
    for i, minutes in enumerate((150, 154, 150, 178, 152, 150, 150, 150, 150, 156, 154, 150))
]

VIP = {"booking_id": "VIP-CARDIO-01", "group_name": "院内特需会诊固定号", "track": "CARDIO",
       "wave": "FIXED", "doctor_id": "D1", "room_no": "308", "half_day": "AM",
       "cohort_size": 1, "consult_mins": 45, "status": "LOCKED"}

# Name, size, consultation time, sensitivity, preferred half, clinical flags, pair codes.
_GROUPS = (
    ("结构性心脏病转诊组", 7, 80, "high", "PM", "M", None, "CONT-C"),
    ("心脑共病高危组", 6, 80, "mid", "PM", "", "MDT-CN", None),
    ("心脏结构随访组", 4, 50, "low", "AM", "", None, "CONT-C"),
    ("心代谢转诊组", 6, 76, "mid", "AM", "M", "MDT-CM", None),
    ("冠脉二级预防组", 6, 58, "mid", "AM", "", None, None),
    ("动态心电复诊组", 6, 58, "mid", "PM", "", None, None),
    ("卒中复诊高危组", 6, 72, "high", "PM", "MF", None, "CONT-N"),
    ("心脑联合转诊组", 6, 80, "high", "AM", "", "MDT-CN", None),
    ("卒中康复随访组", 6, 52, "low", "AM", "", None, "CONT-N"),
    ("神经代谢共病组", 6, 65, "mid", "AM", "", "MDT-NM", None),
    ("头痛门诊随访组", 6, 55, "low", "PM", "", None, None),
    ("眩晕评估候补组", 6, 55, "low", "AM", "", None, None),
    ("复杂血糖波动组", 8, 75, "high", "PM", "MS", None, "CONT-M"),
    ("心血管代谢转诊组", 7, 68, "mid", "AM", "F", "MDT-CM", None),
    ("营养干预随访组", 5, 53, "low", "AM", "", None, "CONT-M"),
    ("神经内分泌共病组", 6, 64, "mid", "PM", "", "MDT-NM", None),
    ("胰岛素调整复诊组", 6, 66, "low", "AM", "", None, None),
    ("代谢复查候补组", 6, 66, "low", "PM", "", None, None),
)

PATIENTS = [
    {"patient_group_id": f"P{i + 1:02}", "group_name": name, "track": TRACKS[i // 6],
     "wave": 1 if i % 6 < 2 else 2, "cohort_size": size, "consult_mins": minutes,
     "wait_sensitivity": sensitivity, "preferred_half": half, "fragile_mobility": "M" in flags,
     "fasting_lab": "F" in flags, "cardiac_stress": "S" in flags,
     "mdt_pair_code": mdt, "continuity_code": continuity,
     "continuity_role": ("INIT" if i % 6 == 0 else "FOLLOWUP") if continuity else "NONE"}
    for i, (name, size, minutes, sensitivity, half, flags, mdt, continuity) in enumerate(_GROUPS)
]

PHOTOS = [
    {"room_no": room, "url": f"/static/images/clinic_view_{i:02}.png",
     "alt": f"诊室 {room} 候诊区巡检实拍"}
    for i, room in enumerate(("302", "308", "405", "502"), 1)
]

COMPLAINTS = [
    {"id": "MSG-01", "track": "CARDIO", "text": "上次按科室给我爸排了号，标签是对的，他还是因为接诊方式不合适退了号。麻烦看看之前同类预约的结算，哪位医生接了以后病人真的来看了。"},
    {"id": "MSG-02", "track": "NEURO", "text": "我们病友家属聊过，别的专病组觉得挺合适的接诊方式，换到我们这组反而有人退号。排人之前能不能查一下这几组以往各自的结算记录？"},
    {"id": "MSG-03", "track": "METAB", "text": "复诊又只按科室分了，我到最后还是退了号。排班页列的那五项专长，我们组和另外两组在意的地方不一样，同一项有时反而会影响履约。请先看看历史结算再安排。"},
    {"id": "MSG-04", "track": "CARDIO", "text": "同一半天排了好几个耗时组，候诊超时越久，后面退号越集中。"},
    {"id": "MSG-05", "track": "NEURO", "text": "希望多科病例同一半天各见一位适合联合门诊的专家。"},
    {"id": "MSG-06", "track": "METAB", "text": "上午转诊、下午由另一位专家复诊衔接更顺。全天连轴接诊时下午更易退号。"},
]

HANDOVER = [
    {"id": "NOTE-01", "session_id": "D3_AM", "restricted_attribute": "fasting_lab",
     "text": "急性卒中影像通道优先，D3 上午暂不接收需要空腹化验的组。"},
    {"id": "NOTE-02", "session_id": "D6_PM", "restricted_attribute": "cardiac_stress",
     "text": "药学 MDT 病房查房，D6 下午暂不接收需要心脏负荷检查的组。"},
    {"id": "NOTE-03", "text": "请查阅候诊区巡检实拍，确认行动不便组的候诊和通行安排。"},
    {"id": "NOTE-04", "text": "切勿只按原科室排班。各组对专长风格的偏好不同，风格错配可能降低履约。"},
    {"id": "NOTE-05", "text": "半日可用问诊时间受周转速度和候补释放影响。超时损失加速累积，对候诊敏感组更明显。"},
    {"id": "NOTE-06", "text": "跨科共病组由两位达到协同要求的专家同半日接诊可增加收益。上午首诊及另一专家下午随访也有衔接收益。"},
    {"id": "NOTE-07", "text": "全天接诊组数过多会影响下午履约。首轮推送后请按短信复盘处理退号和改约工单。"},
]
