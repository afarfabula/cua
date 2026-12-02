from pathlib import Path
import os
import sys

from PIL import Image, ImageDraw, ImageFont

SERVICES = Path(__file__).resolve().parents[1] / "services"
sys.path.insert(0, str(SERVICES))
from model import BASE_DEPOSITS, BASE_VALUES, bid, cid

BACKGROUND = "#f4f8fc"
INK = "#183f55"
ORANGE = "#cb6444"
BLUE = "#1765a0"
NOTICE = "初版底图 · 抽佣修订见分析台（8081），保证金调整见结算台（8083）"
FONT_CANDIDATES = (
    os.environ.get("DELIVERY_CJK_FONT"),
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "NotoSansCJK-Regular.ttc",
)


def chinese_font():
    for path in filter(None, FONT_CANDIDATES):
        try:
            ImageFont.truetype(path, 20)
        except OSError:
            continue
        return path
    raise RuntimeError("Install a CJK font such as Noto Sans CJK or set DELIVERY_CJK_FONT")


def render(output=SERVICES / "order_heatmap.png"):
    font = chinese_font()
    small, regular, large = (ImageFont.truetype(font, size) for size in (14, 20, 31))
    image = Image.new("RGB", (1280, 810), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((34, 24), "新区订单热力图", font=large, fill=INK)
    draw.text((36, 67), NOTICE, font=regular, fill=INK)
    draw.text((36, 102), "街区标注季度抽佣（1 px = 5 元） · 通道标注编号与保证金（元）", font=small, fill=INK)

    x0, y0, dx, dy = 175, 155, 220, 165
    for b, value in enumerate(BASE_VALUES):
        row, col = divmod(b, 4)
        x, y = x0 + col*dx, y0 + row*dy
        warmth = (value - 15) * 2
        fill = (255, 242 - warmth//2, 230 - warmth*2//3)
        draw.rounded_rectangle((x+6, y+6, x+dx-6, y+dy-6), radius=10, fill=fill)
        draw.text((x+54, y+48), f"{bid(b)}   ¥{value}", font=regular, fill="#442d2c")
        draw.rectangle((x+42, y+106, x+42+value//5-1, y+117), fill=ORANGE)

    for e, deposit in enumerate(BASE_DEPOSITS):
        if e < 16:
            row, col = divmod(e, 4)
            x, y = x0 + col*dx + dx//2, y0 + row*dy
        else:
            row, col = divmod(e-16, 5)
            x, y = x0 + col*dx, y0 + row*dy + dy//2
        label = f"{cid(e)} / ¥{deposit}"
        width = int(draw.textlength(label, font=small)) + 17
        border = "#8552a2" if e == 4 else "#315c76"
        draw.rounded_rectangle((x-width//2, y-13, x+width//2, y+13), radius=6,
                               fill="white", outline=border, width=2)
        draw.text((x, y), label, anchor="mm", font=small, fill=border)

    draw.rounded_rectangle((18, 672, 1261, 795), radius=10, fill="white", outline="#d8e2eb")
    draw.text((28, 680), "通道保证金标尺 (1 px = 1 元)", font=regular, fill=INK)
    draw.text((365, 684), NOTICE, font=small, fill=INK)
    draw.text((986, 684), "医药急送专线 H_1_0（平台锁定）", font=small, fill="#8552a2")
    for e, deposit in enumerate(BASE_DEPOSITS):
        row, col = divmod(e, 16)
        x, y = 28 + col*78, 716 + row*38
        draw.rectangle((x, y, x+deposit-1, y+6), fill=BLUE)
        draw.text((x, y+10), cid(e), font=small, fill=INK)

    image.save(output, optimize=True)


if __name__ == "__main__":
    render()
