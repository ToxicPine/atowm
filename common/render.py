"""Expand palette roles in native config files, failing on unknown names."""

import json
import sys
from pathlib import Path
from string import Template


def render(template: str, colors: dict[str, str]) -> str:
    values = {"colors": json.dumps(colors), **colors}
    for name, color in colors.items():
        values[f"hex_{name}"] = color.removeprefix("#")
        values[f"rgb_{name}"] = ", ".join(f"{c} / 255." for c in bytes.fromhex(color[1:]))
    return Template(template).substitute(values)


if __name__ == "__main__":
    ui = json.loads(Path(sys.argv[1]).read_text())["ui"]
    sys.stdout.write(render(sys.stdin.read(), ui))
