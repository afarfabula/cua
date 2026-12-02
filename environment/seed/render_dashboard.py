"""Render the baseline dashboard and document its lossless RGB sampling grid.

BOM cells: sample (184 + 73*c, 497 + 43*m) and look up the color in CELL.
Yield knots: sample the marker column KNOT_X[k] + 5*(c-3) for C1..C5.
The marker center is at Y_TOP + (1000 - permille)*Y_STEP. In the plot,
take the midpoint of the first and last row matching the curve's RGB
at that column. Each marker has a seven-pixel vertical span.
C0 is protected and has the flat curve [1000, 1000, 1000].
"""

import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from environment.seed.instance import BASE_BOM, COMPONENTS, CURVES, LINE_MODULES, MODULES, PRODUCTS, TARGETS

OUTPUT = Path(__file__).resolve().parents[1] / "services" / "bom_yield_dashboard.png"
IMAGE_SIZE = (1400, 820)
PAPER, INK, MUTED, LIGHT = "#ffffff", "#13243a", "#4e6176", "#e2e9f0"
CELL = ["#f4f7fa", "#d9eaf3", "#accfe1", "#74a9c1", "#4a829e"]
COLORS = ["#16758b", "#9551a0", "#b25418", "#355db1", "#227d5c"]
CELL_LEFT, CELL_TOP, CELL_DX, CELL_DY = 178, 479, 73, 43
CELL_WIDTH, CELL_HEIGHT = 56, 36
CELL_SAMPLE = (6, 18)
KNOT_X = [776, 1020, 1264]
KNOT_DX, KNOT_RADIUS = 5, 3
Y_TOP, Y_STEP, Y_MIN = 205, 3, 900
TABLE_X = [919, 1103, 1287]
TARGET_ORIGIN, TARGET_SCALE = 448, 5
TARGET_Y = [245, 303, 361]
TARGET_COLOR = "#335e79"


@lru_cache(maxsize=None)
def font(size):
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = [windows / "msyh.ttc", windows / "simhei.ttf",
                  Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                  Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")]
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size)
    raise RuntimeError("Install Microsoft YaHei, SimHei, Noto Sans CJK or WenQuanYi to render the dashboard")


def render(path=OUTPUT):
    image = Image.new("RGB", IMAGE_SIZE, PAPER)
    draw = ImageDraw.Draw(image)

    def label(x, y, value, size=17, fill=INK, anchor="la"):
        draw.text((x, y), str(value), font=font(size), fill=fill, anchor=anchor)

    draw.rectangle((0, 0, 1399, 112), fill=INK)
    label(45, 18, "工艺与 BOM 分析台", 35, PAPER)
    label(46, 70, "SMT 周度齐套基线  /  工程工艺与质量", 18, "#c6d7e8")
    label(45, 133, "多层级 BOM 矩阵", 25)
    label(705, 133, "单料回流焊良率曲线", 25)
    draw.line((677, 139, 677, 735), fill=LIGHT, width=2)

    label(45, 190, "产线 / 整机", 16, MUTED)
    label(250, 190, "子模块", 16, MUTED)
    label(448, 190, "合同目标（良品 / 台）", 16, MUTED)
    for l, modules in enumerate(LINE_MODULES):
        y = TARGET_Y[l] - 23
        draw.rounded_rectangle((42, y, 650, y + 47), radius=5, fill="#f5f8fb")
        label(55, y + 9, f"SMT-{l + 1} / {PRODUCTS[l]}", 18)
        for pos, m in enumerate(modules):
            x = 250 + 83 * pos
            draw.rounded_rectangle((x, y + 10, x + 12, y + 35), radius=2, fill=COLORS[m])
            label(x + 17, y + 14, MODULES[m][4:], 14)
        draw.rectangle((TARGET_ORIGIN, y + 19, TARGET_ORIGIN + TARGET_SCALE * TARGETS[l] - 1, y + 27),
                       fill=TARGET_COLOR)
        label(600, y + 9, TARGETS[l], 19)

    label(45, 407, "基线用量（每子模块）", 19)
    for c in range(6):
        label(CELL_LEFT + CELL_WIDTH // 2 + CELL_DX * c, 448, f"C{c}", 17, MUTED, "ma")
    for m, row in enumerate(BASE_BOM):
        y = CELL_TOP + CELL_DY * m
        label(52, y + 8, MODULES[m], 17)
        for c, units in enumerate(row):
            x = CELL_LEFT + CELL_DX * c
            draw.rounded_rectangle((x, y, x + CELL_WIDTH, y + CELL_HEIGHT), radius=5, fill=CELL[units])
            label(x + CELL_WIDTH // 2, y + 5, units, 17, INK, "ma")
    label(47, 659, "C0  AUTO-SEC-MCU  主供锁定 / 禁替", 18, "#244c6b")
    label(47, 698, "基线 BOM 用量色阶", 15, MUTED)
    for i, color in enumerate(CELL):
        x = 236 + 45 * i
        draw.rectangle((x, 698, x + 17, 716), fill=color)
        label(x + 22, 697, i, 14, MUTED)

    def knot_y(permille):
        return Y_TOP + (1000 - permille) * Y_STEP

    for mark in range(Y_MIN, 1001, 20):
        y = knot_y(mark)
        draw.line((760, y, 1342, y), fill=LIGHT, width=1)
        label(750, y, f"{mark / 10:.0f}%", 14, MUTED, "rm")
    for k, x in enumerate(KNOT_X):
        draw.line((x, Y_TOP, x, knot_y(Y_MIN)), fill=LIGHT, width=1)
        label(x, 523, f"{50 * k}%", 15, MUTED, "ma")
    label(1020, 552, "替代料占该料采购总量", 16, MUTED, "ma")
    for k, x in enumerate(TABLE_X):
        label(x, 578, f"{k * 50}%", 14, MUTED, "ma")
    plotted = [[(x + KNOT_DX * (c - 2), knot_y(knot))
                for x, knot in zip(KNOT_X, curve, strict=True)] for c, curve in enumerate(CURVES[1:])]
    for color, points in zip(COLORS, plotted, strict=True):
        draw.line(points, fill=color, width=2)
    for c, (color, points) in enumerate(zip(COLORS, plotted, strict=True)):
        for x, y in points:
            draw.ellipse((x - KNOT_RADIUS, y - KNOT_RADIUS, x + KNOT_RADIUS, y + KNOT_RADIUS), fill=color)
        y = 600 + 26 * c
        draw.line((712, y + 12, 733, y + 12), fill=color, width=3)
        label(741, y, f"C{c + 1}  {COMPONENTS[c + 1]}", 15, color)
        for x, knot in zip(TABLE_X, CURVES[c + 1], strict=True):
            label(x, y, f"{knot / 10:.1f}%", 15, color, "ma")
    draw.rectangle((0, 759, 1399, 819), fill="#f0f5f9")
    label(45, 776, "请核对 8081 ECO 公告并使用回流焊打样台确认本周良率；试产、加急空运及报废费用详见 8083 财务公告。", 16)
    image.save(path, dpi=(192, 192), optimize=True)


if __name__ == "__main__":
    render()
