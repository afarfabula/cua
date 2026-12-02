"""Decode the workbench dashboard's bars, matrix, and yield markers."""

from PIL import Image, ImageColor

CELL = ["#f4f7fa", "#d9eaf3", "#accfe1", "#74a9c1", "#4a829e"]
COLORS = ["#16758b", "#9551a0", "#b25418", "#355db1", "#227d5c"]
Y_TOP, Y_STEP, Y_MIN, KNOT_RADIUS = 205, 3, 900, 3
KNOT_X = (776, 1020, 1264)


def decode(source):
    with Image.open(source) as original:
        image = original.convert("RGB")
    if image.size != (1400, 820):
        raise ValueError("Unexpected workbench chart geometry")

    pixels = image.load()
    cells = [ImageColor.getrgb(color) for color in CELL]
    colors = [ImageColor.getrgb(color) for color in COLORS]
    bom = [[cells.index(pixels[184 + 73 * c, 497 + 43 * m]) for c in range(6)]
           for m in range(4)]

    bar = ImageColor.getrgb("#335e79")
    targets, line_modules = [], []
    for y in (245, 303, 361):
        end = 448
        while end < 651 and pixels[end, y] == bar:
            end += 1
        width = end - 448
        if width == 0 or width % 5:
            raise ValueError(f"Invalid target bar at y={y}")
        targets.append(width // 5)
        line_modules.append([colors.index(pixels[x, y]) for x in (253, 336)])

    curves = [[1000, 1000, 1000]]
    plot_bottom = Y_TOP + (1000 - Y_MIN) * Y_STEP
    for c, color in enumerate(colors, 1):
        knots = []
        for column in KNOT_X:
            x = column + 5 * (c - 3)
            rows = [y for y in range(Y_TOP - KNOT_RADIUS, plot_bottom + KNOT_RADIUS + 1)
                    if pixels[x, y] == color]
            if len(rows) != 2 * KNOT_RADIUS + 1 or rows[-1] - rows[0] != 2 * KNOT_RADIUS:
                raise ValueError(f"Ambiguous yield marker for C{c} at x={x}")
            center = rows[KNOT_RADIUS]
            if (center - Y_TOP) % Y_STEP or not Y_TOP <= center <= plot_bottom:
                raise ValueError(f"Off-grid yield marker for C{c} at x={x}")
            knots.append(1000 - (center - Y_TOP) // Y_STEP)
        curves.append(knots)
    return {"base_bom": bom, "line_modules": line_modules, "targets": targets, "curves": curves}
