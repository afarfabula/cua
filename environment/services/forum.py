"""Public posts and calibration records visible on the community service."""
import json

from .common import PROFILES, ROOT, InfraError

MAPS = [f"/static/maps/map_{i:02d}.png" for i in range(1, 4)]


def public_forum(catalog):
    try:
        anchors = json.loads((ROOT / "seed" / "calibration_anchors.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise InfraError(f"historical enrollment records: {error}") from error
    return {
        "profiles": PROFILES,
        "inbox": {
            "S1": [
                {"date": "2026-08-28", "author": "院系辅导员", "training": ["Tue-S2"],
                 "message": "旧档按周二第 2 节预留校队训练。"},
                {"date": "2026-09-03", "author": "校队教练", "training": ["Wed-S3", "Fri-S2"],
                 "message": "现行训练为周三第 3 节、周五第 2 节，周二原训练停止。"},
            ],
            "S2": [{"date": "2026-09-04", "author": "林书瑶",
                    "message": "请避开全英文且闭卷的班。英文开卷或中文闭卷可以。实验和周明远选同一班次。"}],
            "S3": [{"date": "2026-09-04", "author": "周明远",
                    "message": "请和林书瑶选同一个实验班次。法学双学位的先修情况见学长帖子。"}],
        },
        "reviews": [
            {"section_id": c["section_id"], "title": c["title"], "language": c["true_language"],
             "exam": c["true_exam"], "message": f"上届课堂与考试确认：{c['true_language']} / {c['true_exam']}。"}
            for c in catalog.values() if c["language_listed"] == "双语/待定"
        ],
        "prerequisite_posts": [
            {"section_id": c["section_id"], "title": c["title"], "student": u, "requires": courses,
             "message": f"选这门课前先核对：{'、'.join(courses)}。"}
            for c in catalog.values() for u, courses in c["prerequisites"].items()
        ],
        "maps": MAPS,
        "method_notes": [
            "陈驰说，同一天先上理论课、后到工作室动手，或者上午做完下午再听老师讲，都更容易把知识用起来。"
            "他也提醒，课挤在同一天很累，一周几乎全是讲授课也容易走神。",
            "林书瑶喜欢必修和通识里都留点小班讨论的机会，前提是一周的作业量撑得住。"
            "周明远想把法律伦理课和能动手的项目课搭着选，再留出一整天读材料。",
            "两位室友想选同一个小班实验，实验那天尽量别在短课间换楼。"
            "连着两节换楼，有时只是多走几步，有时赶到下一间教室就很累。看地图和现场路牌，比只看校区名靠谱。"
            "往届课表都含统一锁定班，表里的赶课折损按人登记，净分也没有计入模拟次数。",
            "翻了往届抽签记录，热门志愿往往先受影响。热度一样时，可以留意名单里的同学顺序和班号。"
            "大家抢同一个热门班，或者整组志愿特别扎堆，都可能卡住候补释放。"
            "平时也会碰上个别落选或小众班停开；赶上限额，连没填过的风险班也可能停。",
        ],
        "history": anchors["history"],
        "lottery_logs": anchors["lottery_logs"],
    }
