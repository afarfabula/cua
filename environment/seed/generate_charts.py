"""Render the catalog cohorts as reproducible, spoiler-free PNG charts."""
import argparse
import json
from pathlib import Path
import warnings

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager, ft2font, pyplot as plt
from PIL import Image

ENV = Path(__file__).resolve().parents[1]
LABELS = ("Europe / US micro payments", "APAC high-ticket payments",
          "Digital gift cards", "Subscription renewals")
FONTS = ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans")


def title_for(chinese, english):
    for name in FONTS:
        try:
            path = font_manager.findfont(name, fallback_to_default=False)
        except ValueError:
            continue
        font = ft2font.FT2Font(path)
        if all(font.get_char_index(ord(letter)) for letter in chinese):
            return chinese, font_manager.FontProperties(fname=path, size=19)
    return english, font_manager.FontProperties(family="DejaVu Sans", size=19)


def generate(destination):
    catalog = json.loads((ENV / "seed" / "catalog.json").read_text(encoding="utf-8"))
    destination.mkdir(parents=True, exist_ok=True)
    bounds = catalog["bucket_bounds"]
    labels = [f"{low}–{high - 1}" for low, high in zip(bounds, bounds[1:])]
    for i, ((channel, series), english) in enumerate(zip(catalog["channels"].items(), LABELS), 1):
        title, font = title_for(series["name"], english)
        chart, axis = plt.subplots(figsize=(10, 6.4), dpi=100)
        try:
            chart.patch.set_facecolor("#f0f4f5")
            axis.set_facecolor("#ffffff")
            chart.subplots_adjust(left=.111, bottom=.222, right=.965, top=.806)
            chart.text(.11, .905, title, fontproperties=font, color="#172f3a")
            chart.text(.11, .854, channel + "  |  Historical labeled card-test cohorts",
                       color="#496670", fontsize=10)
            for key, label, color, marker in (
                ("legitimate", "Legitimate orders", "#08766e", "o"),
                ("fraud", "Confirmed fraud", "#ba394c", "D"),
                ("normal_burst", "Black Friday legitimate burst (control)", "#395d91", "s"),
            ):
                axis.plot(labels, series[key], color=color, linewidth=2, marker=marker,
                          markersize=5, label=label)
            axis.set_yscale("symlog", linthresh=10)
            axis.set_ylim(bottom=0)
            axis.set_ylabel("Labeled orders (symlog scale)")
            axis.set_xlabel("Risk score bucket")
            axis.grid(axis="y", color="#dbe4e8")
            axis.set_axisbelow(True)
            axis.spines[["top", "right"]].set_visible(False)
            axis.legend(loc="upper center", bbox_to_anchor=(.5, -.22), ncols=3, frameon=False)
            target = destination / f"chart_{i:02}.png"
            with warnings.catch_warnings():
                warnings.filterwarnings("error", message=r"Glyph.*missing from font")
                chart.savefig(target, dpi=100)
            with Image.open(target) as png:
                if png.format != "PNG" or png.size != (1000, 640):
                    raise ValueError(f"Unexpected chart format at {target}")
                png.verify()
        finally:
            plt.close(chart)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ENV / "services" / "static" / "charts")
    generate(parser.parse_args().output)
