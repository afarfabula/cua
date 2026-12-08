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
            "同一门课，有人看重理论深度，有人更在意口碑和讨论，也有人觉得做得出一个项目才算学到手。往届三个人的评价差得挺多。",
            "陈驰说，有些天的课看着都不错，排在一起却容易累。一天的节奏和一周里反复听讲的感觉也不一样。",
            "林书瑶回忆，有几周讨论特别有收获，也有几周光顾着赶作业。两种课表单看课程名还挺像。",
            "周明远说，有的跨学科搭配能帮他读懂材料，也有的只是两边都忙。整周怎么留时间，会影响他最后的感受。",
            "两位室友聊起实验时，除了班上的体验，也常提到实验当天从上一间教室走过来的感受。",
            "连着两节换楼，有时只是多走几步，有时赶到下一间教室就很累。看地图和现场路牌，比只看校区名靠谱。"
            "往届课表都含统一锁定班，表里的赶课折损按人登记，净分也没有计入模拟次数。",
            "HIST-01 到 HIST-14 记下了这些差异。有几张课表看着很像，分数却差不少，从单处改动的模拟里更容易看出缘由。",
            "翻了往届抽签记录，热门志愿往往先受影响。热度一样时，可以留意名单里的同学顺序和班号。"
            "大家抢同一个热门班，或者整组志愿特别扎堆，都可能卡住候补释放。"
            "平时也会碰上个别落选或小众班停开；赶上限额，连没填过的风险班也可能停。",
        ],
        "history": anchors["history"],
        "lottery_logs": anchors["lottery_logs"],
    }
