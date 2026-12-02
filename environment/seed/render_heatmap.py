"""Render the operations chart as a static, pixel-decodable PNG."""

import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES))
from hotel_model import CANCELLATION, DEMAND, LONG_SHARE, NO_SHOW, SIGNPOST  # noqa: E402


WIDTH, HEIGHT = 1280, 630
INK, MUTED, EDGE = "#203444", "#4c5f69", "#dcded8"
BAR, TAIL = (42, 111, 104), (159, 103, 54)
ROOM_LABELS = ("大床房 DLX", "行政套房 STE", "亲子房 FAM")


def cjk_font(size):
    system = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    paths = (
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        system / "msyh.ttc", system / "simhei.ttf",
    )
    for path in paths:
        if path.is_file():
            return ImageFont.truetype(str(path), size, index=2 if "/noto/" in path.as_posix() else 0)
    raise RuntimeError("Install Noto Sans CJK, Microsoft YaHei, or SimHei to render the chart")


def heat(value):
    return (246 - 2 * value, 245 - (130 * value // 100), 225 - (90 * value // 100))


def render(path):
    image = Image.new("RGB", (WIDTH, HEIGHT), "#f1efe8")
    draw = ImageDraw.Draw(image)
    fonts = {n: cjk_font(n) for n in (12, 13, 14, 15, 16, 18, 22, 34)}

    def label(x, y, value, size=16, color=INK, anchor="lt"):
        draw.text((x, y), str(value), fill=color, font=fonts[size], anchor=anchor)

    draw.rectangle((0, 0, WIDTH, 114), fill="#203444")
    label(40, 26, "国庆房务 · 需求与退订监测", 34, "#fffdf3")
    label(42, 78, "10 月 1 日至 5 日  /  三种房型  /  D2–D4 为高峰夜", 16, "#d9e8e5")
    draw.rounded_rectangle((34, 136, 635, 521), radius=12, fill="#fffdf8", outline=EDGE)
    draw.rounded_rectangle((651, 136, 1246, 521), radius=12, fill="#fffdf8", outline=EDGE)
    label(56, 153, "基础需求热度", 22)
    label(670, 153, "历史退订率与临期爽约尾部", 22)
    label(56, 188, "热度指数（0–100）  ·  连住占比为需求结构", 14, MUTED)
    label(670, 188, "按房型与发布轮次分布（%）", 14, MUTED)

    for n in range(5):
        label(190 + n * 65, 226, f"D{n + 1}", 15, anchor="mt")
    label(548, 226, "连住占比", 15, anchor="mt")
    for r, room in enumerate(ROOM_LABELS):
        y = 249 + r * 62
        label(56, y + 17, room, 14)
        for n, value in enumerate(DEMAND[r]):
            x = 163 + n * 65
            draw.rounded_rectangle((x, y, x + 54, y + 46), radius=5, fill=heat(value))
            label(x + 27, y + 23, value, 18, "#ffffff" if value >= 59 else INK, "mm")
        draw.rectangle((494, y + 18, 594, y + 29), fill="#e9ebe4")
        draw.rectangle((494, y + 18, 493 + LONG_SHARE[r], y + 29), fill=BAR)
        label(608, y + 22, f"{LONG_SHARE[r]}%", 13, anchor="rm")
    for value in range(101):
        x = 163 + 3 * value
        draw.rectangle((x, 455, x + 2, 468), fill=heat(value))
    for value in (0, 25, 50, 75, 100):
        x = 163 + 3 * value
        draw.line((x, 468, x, 473), fill=MUTED)
        label(x, 479, value, 12, MUTED, "mt")
    label(492, 455, "低 → 高", 13, MUTED)

    axis, scale = 900, 14
    for value in (0, 5, 10, 15, 20):
        x = axis + scale * value
        draw.line((x, 235, x, 487), fill="#e2e6df")
        label(x, 217, f"{value}%", 13, anchor="mt")
    for r, room in enumerate(ROOM_LABELS):
        y = 246 + 84 * r
        label(671, y + 25, room, 14)
        for w, (name, value) in enumerate(zip(("T-14", "T-5", "T-1", "爽约"), (*CANCELLATION[r], NO_SHOW[r]))):
            bar_y = y + 18 * w
            color = TAIL if w == 3 else BAR
            label(878, bar_y + 4, name, 12, MUTED, "rm")
            draw.rectangle((axis, bar_y, axis + value * scale - 1, bar_y + 8), fill=color)
            label(axis + value * scale + 7, bar_y + 4, f"{value}%", 12, MUTED, "lm")
    draw.rounded_rectangle((34, 544, 1246, 599), radius=8, fill="#e5ede6")
    left, right = SIGNPOST.split("；", maxsplit=1)
    label(55, 553, left + "；", 15, "#26453d")
    label(55, 575, right, 15, "#26453d")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, optimize=True)


if __name__ == "__main__":
    render(SERVICES / "static" / "demand_cancel_heatmap.png")
