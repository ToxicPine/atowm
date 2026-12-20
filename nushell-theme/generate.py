"""Generate one dark palette for Nushell and Foot at Nix build time."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from atowm_common.colors import HUES, palette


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


def generate(output: Path) -> None:
    template = Path(__file__).with_name("theme.nu.in")
    colors = palette()
    script = output / "share/nushell/vendor/autoload/50-atowm.nu"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(template.read_text().replace("@palette@", json.dumps(colors, indent=4)))
    (output / "share/atowm").mkdir(exist_ok=True)
    (output / "share/atowm/foot.ini").write_text(foot_config(colors))


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
