"""Generate the Nushell autoload script from the shared palette."""

import json
import sys
from pathlib import Path

from atowm_common.colors import palette


def generate(output: Path) -> None:
    script = output / "share/nushell/vendor/autoload/50-atowm.nu"
    script.parent.mkdir(parents=True, exist_ok=True)
    template = Path(__file__).with_name("theme.nu.in").read_text()
    script.write_text(template.replace("@palette@", json.dumps(palette(), indent=4)))


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
