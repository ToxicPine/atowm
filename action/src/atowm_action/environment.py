"""The environment these commands were started with."""

import os
from collections.abc import Mapping
from pathlib import Path

INHERITED: Mapping[str, str] = dict(os.environ)
# For tools whose output is parsed. Translations and decimal commas would break it.
UNTRANSLATED: Mapping[str, str] = {**INHERITED, "LC_ALL": "C"}
HOME = Path.home()
