"""Known optional integrations. Configuration selects names, never import paths."""

from collections.abc import Callable, Iterable

from atowm.integrations.waterfall import Waterfall
from atowm.keybindings import DEFAULTS, Keybindings
from atowm.status.item import StatusItem

PROVIDERS: dict[str, type[StatusItem]] = {"waterfall": Waterfall}


def load(
    names: Iterable[str], changed: Callable[[], None], keys: Keybindings = DEFAULTS
) -> dict[str, StatusItem]:
    for name in names:
        if name not in PROVIDERS:
            raise ValueError(f"Unknown status integration: {name}")
    return {name: PROVIDERS[name](changed, keys) for name in dict.fromkeys(names)}
