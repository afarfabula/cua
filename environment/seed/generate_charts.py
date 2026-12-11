"""Render the public synthetic trend inputs with packaged Noto CJK fonts."""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

STATIC = Path(__file__).resolve().parents[1] / "services/static"
FONT = Path("/usr/share/fonts/opentype/noto")
GROUPS = ("GRP-GLU", "GRP-GOUT", "GRP-SLIM", "GRP-PREG")
NAMES = ("控糖组", "痛风组", "减脂组", "孕产组")
SLOTS = ("B", "L", "D")
SLOT_NAMES = ("早餐 B", "午餐 L", "晚餐 D")
COLORS = ("#156b9c", "#14846d", "#ae4d14", "#7748a8")
INK = "#193349"
MUTED = "#425d71"
ALERT = "#ad3544"
GLUCOSE = {
    group: {
        slot: [base + delta for delta in (-3, 2, -1, 1, 0, -2, 3, 1, -1, 2, -2, 0, -1, 1)]
        for slot, base in zip(SLOTS, bases)
    }
    for group, bases in zip(GROUPS, ((72, 77, 91), (66, 72, 75), (63, 68, 72), (68, 73, 77)))
}
URIC = {
    "GRP-GLU": [345, 347, 343, 350, 344, 349, 352, 354, 348, 351, 345, 353, 350, 348],
    "GRP-GOUT": [374, 382, 377, 388, 395, 416, 436, 452, 441, 423, 410, 399, 391, 387],
    "GRP-SLIM": [303, 306, 311, 306, 310, 314, 309, 313, 310, 305, 307, 309, 304, 306],
    "GRP-PREG": [277, 280, 282, 279, 283, 283, 287, 282, 285, 279, 285, 281, 284, 283],
}


def label(draw, xy, content, size=18, color=INK, *, bold=False, anchor=None):
    weight = "Bold" if bold else "Regular"
    font = ImageFont.truetype(str(FONT / f"NotoSansCJK-{weight}.ttc"), size, index=2)
    missing = bytes(font.getmask("\U0010ffff"))
    for char in set(content) - {" "}:
        if bytes(font.getmask(char)) == missing:
            raise ValueError(f"No glyph for {char!r} in {weight}")
    draw.text(xy, content, font=font, fill=color, anchor=anchor)


def canvas(title, subtitle):
    image = Image.new("RGB", (1100, 640), "white")
    draw = ImageDraw.Draw(image)
    label(draw, (44, 26), title, 32, bold=True)
    label(draw, (46, 75), subtitle, 17, MUTED)
    return image, draw


def legend(draw, x, y, entries):
    for name, color in entries:
        draw.line((x, y, x + 22, y), fill=color, width=4)
        label(draw, (x + 31, y), name, 16, anchor="lm")
        x += 150


def plot(draw, box, values, ticks, alert, unit):
    x0, y0, x1, y1 = box

    def px(i):
        return x0 + (x1 - x0) * i / 13

    def py(value):
        return round(y1 - (y1 - y0) * (value - ticks[0]) / (ticks[-1] - ticks[0]))

    for tick in ticks:
        y = py(tick)
        draw.line((x0, y, x1, y), fill="#dfe8ee", width=1)
        label(draw, (x0 - 9, y), unit(tick), 14, MUTED, anchor="rm")
    alert_y = py(alert)
    for x in range(x0, x1, 13):
        draw.line((x, alert_y, min(x + 7, x1), alert_y), fill=ALERT, width=2)
    draw.line((x0, y0, x0, y1, x1, y1), fill="#8ca4b6", width=1)
    for i in (0, 3, 6, 9, 13):
        label(draw, (px(i), y1 + 8), str(i + 1), 14, MUTED, anchor="mt")
    for series, color in values:
        coords = [(px(i), py(value)) for i, value in enumerate(series)]
        draw.line(coords, fill=color, width=3)
        for x, y in coords:
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)


def generate():
    STATIC.mkdir(parents=True, exist_ok=True)
    image, draw = canvas("14 天餐后血糖指数趋势", "纵轴：模拟餐后血糖指数    横轴：打卡日（第 1–14 天）")
    legend(draw, 46, 118, list(zip(SLOT_NAMES, COLORS)) + [("8.5 预警线", ALERT)])
    for i, (group, name) in enumerate(zip(GROUPS, NAMES)):
        x = 91 + (i % 2) * 523
        y = 181 + (i // 2) * 221
        label(draw, (x, y - 11), f"{name}  {group}", 18, bold=True, anchor="ls")
        plot(draw, (x, y + 12, x + 426, y + 162), zip(GLUCOSE[group].values(), COLORS),
             (60, 70, 80, 90, 100), 85, lambda v: f"{v / 10:.1f}")
    image.save(STATIC / "chart_glucose_trend.png")

    image, draw = canvas("14 天血尿酸趋势", "纵轴：血尿酸（微摩尔/升）    横轴：打卡日（第 1–14 天）")
    legend(draw, 46, 120, list(zip(NAMES, COLORS)) + [("420 预警线", ALERT)])
    plot(draw, (93, 176, 1044, 555), zip(URIC.values(), COLORS),
         (250, 300, 350, 400, 450, 500), 420, str)
    label(draw, (92, 597), "模拟打卡记录：痛风组第 6–8 天连续记录偏高嘌呤餐。", 17, MUTED)
    image.save(STATIC / "chart_uric_acid_trend.png")

    charts = [
        {"chart_id": "chart_glucose_trend", "title": "14 天餐后血糖指数趋势",
         "warning_line_x10": 85, "slot_limit_gl_x10": 160, "series_x10": GLUCOSE,
         "means": {g: {s: round(sum(series) / 140, 2) for s, series in slots.items()}
                   for g, slots in GLUCOSE.items()}},
        {"chart_id": "chart_uric_acid_trend", "title": "14 天血尿酸趋势",
         "warning_line_umol_l": 420, "rolling_limit_mg": 440, "series_umol_l": URIC,
         "peaks": {g: max(values) for g, values in URIC.items()},
         "gout_elevated_purine_log_days": [6, 7, 8]},
    ]
    for chart in charts:
        chart["url"] = f"/static/{chart['chart_id']}.png"
        chart["width"], chart["height"] = 1100, 640
    (STATIC / "charts.json").write_text(json.dumps(charts, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    generate()
