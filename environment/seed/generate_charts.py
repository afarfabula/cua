"""Render the two public moderator figures from offline C99 settlements."""

import argparse
from pathlib import Path
import sys
import warnings

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager, pyplot as plt, ticker

SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES))
from catalog import REDLINES
from engine import run
from recsys10_store import original_history


INK = "#17332e"
GRID = "#dce7df"
GREEN = "#177258"
BLUE = "#3b64a2"
ORANGE = "#a65b29"


def configure_font(explicit):
    known_paths = (
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    )
    if explicit:
        font = Path(explicit)
    else:
        font = next((path for path in known_paths if path.is_file()), None)
    if font is None:
        families = ("Noto Sans CJK SC", "Microsoft YaHei", "SimHei")
        entries = [entry.fname for entry in font_manager.fontManager.ttflist if entry.name in families]
        if not entries:
            raise RuntimeError("Install a CJK font or pass its path with --font.")
        font = Path(entries[0])
    font_manager.fontManager.addfont(font)
    plt.rcParams.update({
        "font.family": font_manager.FontProperties(fname=font).get_name(), "axes.unicode_minus": False,
        "text.color": INK, "axes.labelcolor": INK, "xtick.color": INK, "ytick.color": INK,
        "axes.edgecolor": GRID, "axes.spines.top": False, "axes.spines.right": False,
        "font.size": 10, "savefig.facecolor": "white",
    })


def panels(title, subtitle):
    fig, axes = plt.subplots(1, 2, figsize=(10, 6), dpi=100)
    fig.subplots_adjust(left=.10, right=.96, top=.73, bottom=.17, wspace=.36)
    fig.text(.075, .91, title, fontsize=23, weight="bold")
    fig.text(.075, .847, subtitle, fontsize=11, color="#446158")
    for axis in axes:
        axis.set_axisbelow(True)
        axis.grid(axis="y", color=GRID, linewidth=.8)
    return fig, axes


def settle(weights, *, regime=2, seed=700):
    return run("--historical", 3500, 8000, 320, 200, 250, 400, 330, seed,
               regime, *weights)["t1_breakdown"]


def report_chart(output):
    fig, (left, right) = panels(
        "版主整理的举报高峰对比图", "往届创作者周监测 · 热榜扩散、讨论叠加和混排场次")
    shares = [5, 8, 11, 14, 17, 20, 23, 26]
    variants = (
        ("热榜单独加量", BLUE, "o", lambda b: (16, b, 22, 9, 43-b)),
        ("热榜与讨论同时加量", ORANGE, "s", lambda b: (15, b, 14, b, 61-2*b)),
        ("多样性混排缓冲", GREEN, "^", lambda b: (11, b, 15, 7, 57-b)),
    )
    for label, color, marker, split in variants:
        rates = [settle(split(share))["report_rate_bp"] / 100 for share in shares]
        left.plot(shares, rates, linewidth=2, marker=marker, markersize=4, label=label, color=color)
    redline = REDLINES["report_rate_bp"] / 100
    left.axhline(redline, linestyle="--", linewidth=1.4, color="#526b62",
                 label=f"社区健康红线 {redline:.2f}%")
    left.set_title("隔夜举报率随配比的变化", loc="left", pad=12)
    left.set_xlabel("热榜策略占比（%）")
    left.set_ylabel("T+1 举报率")
    left.yaxis.set_major_formatter(ticker.PercentFormatter(100))
    left.legend(loc="upper left", frameon=False, fontsize=8)

    cases = original_history()
    points = ((3, "热点涌入", ORANGE, (-10, 10), "right"),
              (5, "新人发现", GREEN, (-10, 10), "right"),
              (6, "观点争论", ORANGE, (-10, 10), "right"),
              (9, "兴趣混排", GREEN, (10, 10), "left"))
    for index, label, color, offset, alignment in points:
        row = cases[index]
        clicks, rate = row["t0_clicks"], row["t1_breakdown"]["report_rate_bp"] / 100
        right.scatter(clicks, rate, c=color, s=50, zorder=3)
        right.annotate(label, (clicks, rate), xytext=offset, textcoords="offset points", ha=alignment)
    right.axhline(redline, linestyle="--", linewidth=1.4, color="#526b62")
    right.set_title("同日点击与隔夜举报", loc="left", pad=12)
    right.set_xlabel("T+0 点击指数")
    right.set_ylabel("T+1 举报率")
    right.set_xlim(11300, 13900)
    right.set_ylim(0, 15)
    right.yaxis.set_major_formatter(ticker.PercentFormatter(100))
    fig.text(.075, .072, "左图的联合场次让讨论与热榜等量变化。右图分别展示四个往届场次。", fontsize=9)
    fig.savefig(output / "chart_report_peak.png")
    plt.close(fig)


def cohort_chart(output):
    fig, (left, right) = panels(
        "新老用户兴趣分布图", "往届探索场次 · 分人群观察留存偏好与举报影响")
    anchor = (18, 8, 20, 16, 28)
    state = {"regime": 1, "seed": 900}
    baseline = settle(anchor, **state)
    groups = ("A 深度回访", "B 热榜扩散", "C 新人扶持", "D 观点讨论", "E 多样混排")
    reactions = [settle([weight + (4 if bucket == focal else -1)
                         for bucket, weight in enumerate(anchor)], **state) for focal in range(5)]
    for cohort, field, color, shift, report_weight in (
        ("新用户", "new_cohort_net", GREEN, -.17, 2),
        ("核心老用户", "vet_cohort_net", BLUE, .17, 3),
    ):
        changes = [(row["report_rate_bp"] - baseline["report_rate_bp"]) * report_weight
                   for row in reactions]
        position = [index + shift for index in range(5)]
        left.barh(position, [row[field] - baseline[field] + penalty
                             for row, penalty in zip(reactions, changes)],
                  height=.3, color=color, label=cohort)
        right.barh(position, changes, height=.3, color=color, label=cohort)
    for axis in (left, right):
        axis.set_yticks(range(5), groups)
        axis.invert_yaxis()
        axis.axvline(0, linewidth=1, color="#526b62")
        axis.grid(False, axis="y")
        axis.grid(True, axis="x", color=GRID, linewidth=.8)
    left.set_title("留存偏好", loc="left", pad=12)
    left.set_xlabel("留存分变化（分）")
    right.set_title("举报敏感度", loc="left", pad=12)
    right.set_xlabel("举报扣分变化（分）")
    handles, labels = left.get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(.52, .072),
               frameon=False, ncols=2)
    fig.text(.075, .035, "对照同一混排场次，每次只提高一个策略的份额，其余策略等量回吐。", fontsize=9)
    fig.savefig(output / "chart_cohort_interest.png")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--font")
    parser.add_argument("--output", type=Path, default=SERVICES / "static" / "images")
    options = parser.parse_args()
    configure_font(options.font)
    options.output.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():
        warnings.filterwarnings("error", message=r"Glyph .* missing from font")
        report_chart(options.output)
        cohort_chart(options.output)


if __name__ == "__main__":
    main()
