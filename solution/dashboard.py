"""Read the workbench's visible matrix, bars, and plotted knot markers."""

from PIL import Image, ImageColor

CELL = ["#f4f7fa", "#d9eaf3", "#accfe1", "#74a9c1", "#4a829e"]
COLORS = ["#16758b", "#9551a0", "#b25418", "#355db1", "#227d5c"]


def decode(source):
    with Image.open(source) as original:
        image = original.convert("RGB")
    if image.size != (1400, 820):
        raise ValueError("Unexpected workbench chart geometry")
    cell = [ImageColor.getrgb(color) for color in CELL]
    colors = [ImageColor.getrgb(color) for color in COLORS]
    matrix = [[cell.index(image.getpixel((187 + 73 * c, 493 + 43 * m))) for c in range(6)] for m in range(4)]
    targets, line_modules = [], []
    for l in range(3):
        y = 222 + l * 58
        width = sum(image.getpixel((x, y + 20)) == ImageColor.getrgb("#335e79") for x in range(448, 592))
        if width == 0 or width % 5:
            raise ValueError("Invalid target bar")
        targets.append(width // 5)
        line_modules.append([colors.index(image.getpixel((x + 3, y + 20))) for x in (250, 333)])
    curves = [[1000] * 5]
    for c, color in enumerate(colors):
        knots = []
        for x in (776, 898, 1020, 1142, 1264):
            x += 5 * (c - 2)
            pixels = [y for y in range(202, 509) if image.getpixel((x, y)) == color]
            if len(pixels) != 7 or pixels[-1] - pixels[0] != 6 or (pixels[3] - 205) % 3:
                raise ValueError(f"Ambiguous chart marker for curve {c + 1} at x={x}")
            knots.append(1000 - (pixels[3] - 205) // 3)
        curves.append(knots)
    return {"base_bom": matrix, "line_modules": line_modules, "targets": targets, "curves": curves}
