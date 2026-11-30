"""Hourly dispatch editor and quarter-hour telemetry raster."""

from io import BytesIO
from math import ceil, floor

from fastapi import Body, HTTPException, Response
from PIL import Image, ImageDraw, ImageFont

from common import connection, create_portal, dispatch_rows, numeric, require_uncommitted, rows

app = create_portal("储能调度台", """
<section><div class="section-head"><h1>储能排程</h1><button id="load" class="secondary">重新读取</button></div>
<p id="status" role="status"></p>
<p>正数充电，负数放电。四列依次对应每小时的四个 15 分钟区间。</p>
<form id="dispatch"><div class="table-wrap"><table>
<caption>小时预测与电池功率</caption>
<thead><tr><th>小时</th><th>总负荷 MW</th><th>光伏 MW</th><th>净负荷 MW</th>
<th>第 1 刻 MW</th><th>第 2 刻 MW</th><th>第 3 刻 MW</th><th>第 4 刻 MW</th><th>BUS-0 MW</th></tr></thead>
<tbody id="hours"></tbody></table></div><button id="save" type="submit" disabled>保存排程</button></form></section>
<section><div class="section-head"><h2>15 分钟遥测</h2><button id="refresh-chart" class="secondary">刷新图表</button></div>
<img id="chart" src="/api/ems/telemetry.png" width="1280" height="720" alt="负荷、光伏、计划进口功率、电池效率及荷电状态曲线"></section>
<section><h2>母线</h2><div id="buses"></div></section>
<script src="/assets/ems.js" defer></script>
""")

FORECAST_SQL = """
SELECT CAST(slot / 4 AS INTEGER) AS hour, AVG(net_mw + pv_mw) AS gross_load_mw,
       AVG(pv_mw) AS pv_mw, AVG(net_mw) AS net_load_mw,
       (SELECT reference_mw FROM buses WHERE bus_id = 'BUS-0') AS bus0_mw
FROM park_profile GROUP BY hour ORDER BY hour
"""


def hourly_dispatch(slots):
    return [
        {"hour": hour, "quarter_mw": [row["power_mw"] for row in slots[hour * 4:hour * 4 + 4]],
         "bus0_mw": slots[hour * 4]["bus0_mw"]}
        for hour in range(24)
    ]


def efficiency_samples(db):
    return {row["sample"]: row["efficiency"] for row in db.execute("SELECT * FROM battery_curve")}


def scheduled_soc(slots, curve):
    values = [7.0]
    for row in slots:
        power = row["power_mw"]
        index = min(abs(power) * 10, max(curve))
        start = floor(index)
        eta = curve[start] + (index - start) * (curve.get(start + 1, curve[start]) - curve[start])
        values.append(values[-1] + 0.25 * (power * eta if power >= 0 else power / eta))
    return values


@app.get("/api/ems/status")
def status():
    with connection() as db:
        slots = dispatch_rows(db)
        soc = scheduled_soc(slots, efficiency_samples(db))
        forecast = rows(db, FORECAST_SQL)
        committed = db.execute("SELECT 1 FROM settlement_commits").fetchone() is not None
    checks = {
        "soc_ok": all(2.0 - 1e-6 <= value <= 19.0 + 1e-6 for value in soc),
        "end_soc_ok": soc[-1] >= 6.0 - 1e-6,
        "power_limit_ok": all(abs(row["power_mw"]) <= 8.0 + 1e-6 for row in slots),
        "bus0_ok": all(row["bus0_mw"] == 4.0 for row in slots),
    }
    for row in forecast:
        start = row["hour"] * 4
        row["mean_battery_mw"] = sum(part["power_mw"] for part in slots[start:start + 4]) / 4
        row["end_soc_pct"] = soc[start + 4] * 5
    return {"valid": all(checks.values()), **checks, "settlement_committed": committed,
            "end_soc_pct": soc[-1] * 5, "hourly": forecast}


@app.get("/api/ems/forecast/hourly")
def forecast_hourly():
    with connection() as db:
        return rows(db, FORECAST_SQL)


@app.get("/api/ems/buses")
def buses():
    with connection() as db:
        return rows(db, "SELECT * FROM buses ORDER BY bus_id")


@app.get("/api/ems/dispatch")
def get_dispatch():
    with connection() as db:
        return hourly_dispatch(dispatch_rows(db))


@app.put("/api/ems/dispatch")
def save_dispatch(payload: list[dict] = Body()):
    if len(payload) != 24:
        raise HTTPException(400, "排程必须包含 24 个小时。")
    schedule = {}
    for row in payload:
        hour = row.get("hour")
        if type(hour) is not int or not 0 <= hour < 24 or hour in schedule:
            raise HTTPException(400, "每个小时必须在 0 至 23 之间且仅出现一次。")
        if set(row) - {"hour", "bus0_mw", "power_mw", "quarter_mw"}:
            raise HTTPException(400, "排程包含未定义字段。")
        numeric(row.get("bus0_mw"), "BUS-0", 4, 4)
        if ("quarter_mw" in row) == ("power_mw" in row):
            raise HTTPException(400, "每小时请选择 power_mw 或 quarter_mw。")
        values = row.get("quarter_mw", [row.get("power_mw")] * 4)
        if not isinstance(values, list) or len(values) != 4:
            raise HTTPException(400, "quarter_mw 必须包含四个数字。")
        schedule[hour] = [numeric(value, "电池功率", -8, 8) for value in values]
    with connection(write=True) as db:
        require_uncommitted(db)
        db.executemany("UPDATE dispatch_slots SET power_mw = ? WHERE slot = ?", (
            (power, 4 * hour + quarter)
            for hour, values in schedule.items() for quarter, power in enumerate(values)
        ))
        return hourly_dispatch(dispatch_rows(db))


class Plot:
    def __init__(self, draw, bounds, xmax, ymax, font, *, ymin=0):
        self.draw = draw
        self.left, self.top, self.right, self.bottom = bounds
        self.xmax, self.ymin, self.ymax, self.font = xmax, ymin, ymax, font

    def point(self, x, y):
        return (self.left + x / self.xmax * (self.right - self.left),
                self.bottom - (y - self.ymin) / (self.ymax - self.ymin) * (self.bottom - self.top))

    def grid(self, xticks, yticks):
        line, text = "#33485e", "#c2d0df"
        for value in xticks:
            x, _ = self.point(value, 0)
            self.draw.line((x, self.top, x, self.bottom), fill=line)
            self.draw.text((x, self.bottom + 9), str(value), fill=text, font=self.font, anchor="mt")
        for value in yticks:
            _, y = self.point(0, value)
            self.draw.line((self.left, y, self.right, y), fill=line)
            self.draw.text((self.left - 9, y), str(value), fill=text, font=self.font, anchor="rm")

    def series(self, values, step, color, width=3):
        self.draw.line([self.point(i * step, value) for i, value in enumerate(values)],
                       fill=color, width=width, joint="curve")

    def dashed(self, value, color):
        _, y = self.point(0, value)
        for x in range(self.left, self.right, 16):
            self.draw.line((x, y, min(x + 9, self.right), y), fill=color, width=2)


def render_telemetry(profile, slots, curve):
    image = Image.new("RGB", (1280, 720), "#111e2d")
    draw = ImageDraw.Draw(image)
    small, title = ImageFont.load_default(size=16), ImageFont.load_default(size=22)
    light, blue, gold, mint, red = "#eef5fd", "#71baff", "#ffcb73", "#68e5c0", "#ff677b"
    net = [row["net_mw"] for row in profile]
    pv = [row["pv_mw"] for row in profile]
    grid = [max(0.0, load + slot["power_mw"]) for load, slot in zip(net, slots)]
    soc = [value * 5 for value in scheduled_soc(slots, curve)]

    draw.text((60, 23), "Park telemetry / 15-minute intervals", fill=light, font=title)
    for x, label, color in (
        (60, "Net load", blue), (195, "Rooftop PV", gold), (337, "Planned grid import", mint),
        (583, "14.5 MW demand cap", red),
    ):
        draw.line((x, 68, x + 23, 68), fill=color, width=3)
        draw.text((x + 30, 68), label, fill=light, font=small, anchor="lm")
    upper = Plot(draw, (60, 96, 1220, 328), 24, 30, small)
    upper.grid(range(0, 25, 2), range(0, 31, 5))
    upper.series(net, 0.25, blue, 5)
    upper.series(pv, 0.25, gold)
    upper.series(grid, 0.25, mint, 2)
    upper.dashed(14.5, red)
    for slot, value in enumerate(grid):
        if value > 14.5:
            x, y = upper.point(slot * 0.25, value)
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=red)
    draw.text((640, 374), "Hour of day   |   Power in MW", fill=light, font=small, anchor="mm")

    draw.text((60, 414), "Battery efficiency (%)", fill=light, font=title)
    efficiency = Plot(draw, (60, 452, 607, 638), 8, 100, small)
    efficiency.grid(range(0, 9, 2), range(0, 101, 20))
    efficiency.series([value * 100 for _, value in sorted(curve.items())], 0.1, gold)
    draw.text((333, 679), "Absolute battery power (MW)", fill=light, font=small, anchor="mm")

    draw.text((675, 414), "Scheduled state of charge (%)", fill=light, font=title)
    soc_min, soc_max = min(0, 20 * floor(min(soc) / 20)), max(100, 20 * ceil(max(soc) / 20))
    tick_step = 20 * max(1, ceil((soc_max - soc_min) / 120))
    charge = Plot(draw, (675, 452, 1220, 638), 24, soc_max, small, ymin=soc_min)
    charge.grid(range(0, 25, 4), range(soc_min, soc_max + 1, tick_step))
    charge.series(soc, 0.25, mint)
    draw.text((947, 679), "Hour of day", fill=light, font=small, anchor="mm")

    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@app.get("/api/ems/telemetry.png")
def telemetry():
    with connection() as db:
        profile = rows(db, "SELECT net_mw, pv_mw FROM park_profile ORDER BY slot")
        slots, curve = dispatch_rows(db), efficiency_samples(db)
    return Response(render_telemetry(profile, slots, curve), media_type="image/png")
