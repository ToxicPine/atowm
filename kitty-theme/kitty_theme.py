"""Generate Kitty's font, spacing and ANSI colors from the shared palette."""

import sys
from pathlib import Path

from atowm_common.colors import HUES, palette


def kitty_config(colors: dict[str, str]) -> str:
    lines = [
        "font_family JetBrains Mono",
        "font_size 11",
        "window_padding_width 7.5 9",
        f"background {colors['background']}",
        f"foreground {colors['white']}",
        f"selection_background {colors['selection']}",
        f"selection_foreground {colors['bright_white']}",
        f"cursor {colors['bright_cyan']}",
        f"cursor_text_color {colors['background']}",
    ]
    ansi = ("black", *HUES, "white")
    for offset, prefix in ((0, ""), (8, "bright_")):
        for index, name in enumerate(ansi, offset):
            lines.append(f"color{index} {colors[prefix + name]}")
    return "\n".join(lines) + "\n"


def generate(output: Path) -> None:
    config = output / "share/atowm/kitty.conf"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(kitty_config(palette()))


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
