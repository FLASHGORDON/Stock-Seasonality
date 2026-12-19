"""Draw the app icon (AppIcon.icns) and the menu-bar template image (menubar.png) into the given folder.

Run by macos/build_app.sh; uses only matplotlib (already a dependency) and macOS's iconutil.
"""
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

# A rising line with a dip, the "seasonal" shape, and month bars beneath it.
LINE_X = [0.16, 0.30, 0.42, 0.55, 0.68, 0.84]
LINE_Y = [0.40, 0.55, 0.47, 0.62, 0.58, 0.78]
BARS = [0.10, 0.16, 0.07, 0.13, 0.19, 0.11, 0.15]


def draw(path: Path, px: int, template: bool) -> None:
    # The figure is 1 inch = 72 points wide at every size, so widths in points are a fixed share of the icon.
    fig = plt.figure(figsize=(1, 1), dpi=px)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1), ax.set_ylim(0, 1), ax.axis("off")
    if template:  # black on transparent; macOS tints it for light/dark menu bars
        ink, lw = "black", 72 * 0.1
        ax.plot([0.08, 0.32, 0.5, 0.92], [0.22, 0.6, 0.44, 0.86], color=ink, lw=lw, solid_capstyle="round",
                solid_joinstyle="round")
    else:
        ax.add_patch(FancyBboxPatch((0.06, 0.06), 0.88, 0.88, boxstyle="round,pad=0,rounding_size=0.2",
                                    fc="#13315c", ec="none"))
        for i, h in enumerate(BARS):
            x = 0.17 + i * 0.1
            ax.add_patch(FancyBboxPatch((x, 0.18), 0.06, h, boxstyle="round,pad=0,rounding_size=0.01",
                                        fc="#1baf7a" if i % 3 else "#e34948", ec="none", alpha=0.9))
        ax.plot(LINE_X, LINE_Y, color="white", lw=72 * 0.06, solid_capstyle="round", solid_joinstyle="round")
        ax.scatter(LINE_X[-1:], LINE_Y[-1:], s=(72 * 0.1) ** 2, color="#fab219", zorder=3)
    fig.savefig(path, dpi=px, transparent=True)
    plt.close(fig)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    iconset = out / "AppIcon.iconset"
    iconset.mkdir(exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        draw(iconset / f"icon_{size}x{size}.png", size, False)
        draw(iconset / f"icon_{size}x{size}@2x.png", size * 2, False)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out / "AppIcon.icns")], check=True)
    draw(out / "menubar.png", 40, True)  # shown at 20pt, so sharp on Retina


if __name__ == "__main__":
    main(Path(sys.argv[1]))
