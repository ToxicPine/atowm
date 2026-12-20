"""Generate one dark palette for Nushell and Foot at Nix build time."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from atowm.theme.accents import oklch

# ANSI order. The red and cyan anchors echo the sidebar and active stripe.
HUES = {"red": 16, "green": 155, "yellow": 77, "blue": 248, "magenta": 339, "cyan": 195}


def palette() -> dict[str, str]:
    colors = {
        "background": oklch(0.165, 0.018, 355),
        "selection": oklch(0.38, 0.135, 14),
        "separator": oklch(0.54, 0.080, 10),
        "black": oklch(0.26, 0.025, 355),
        "bright_black": oklch(0.66, 0.038, 355),
        "white": oklch(0.91, 0.019, 12),
        "bright_white": oklch(0.98, 0.009, 15),
    }
    for name, hue in HUES.items():
        colors[name] = oklch(0.76, 0.15, hue)
        colors[f"bright_{name}"] = oklch(0.87, 0.09, hue)
    return colors


def foot_config(colors: dict[str, str]) -> str:
    roles = {
        "background": "background",
        "foreground": "white",
        "selection-background": "selection",
        "selection-foreground": "bright_white",
    }
    for index, name in enumerate(("black", *HUES, "white")):
        roles[f"regular{index}"] = name
        roles[f"bright{index}"] = f"bright_{name}"
    lines = [f"{key}={colors[name][1:]}" for key, name in roles.items()]
    lines.append(f"cursor={colors['background'][1:]} {colors['bright_cyan'][1:]}")
    return "[main]\nfont=JetBrains Mono:size=11\npad=12x10\n\n[colors-dark]\n" + "\n".join(lines) + "\n"


def generate(template: Path, output: Path) -> None:
    colors = palette()
    script = output / "share/nushell/vendor/autoload/50-atowm.nu"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(template.read_text().replace("@palette@", json.dumps(colors, indent=4)))
    (output / "share/atowm").mkdir(exist_ok=True)
    (output / "share/atowm/foot.ini").write_text(foot_config(colors))


if __name__ == "__main__":
    generate(Path(sys.argv[1]), Path(sys.argv[2]))
