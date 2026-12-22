"""Small projections of the existing session readings, independent of bar widgets."""

from collections.abc import Callable
from dataclasses import asdict

from atowm.notifications.center import Notifications
from atowm.notifications.previews import Page
from atowm.reading import Absent, Checking, Failed, Observable, Reading, Unavailable
from atowm.session.events import Detach, Notify, Topic
from atowm.status.network import Connection
from atowm.status.state import SystemState
from atowm.status.targets import Inventory, Targets


def topic[T](source: Observable[T], encode: Callable[[T], object]) -> Topic:
    def subscribe(notify: Notify) -> Detach:
        return source.subscribe(lambda value: notify(lambda: encode(value)))

    return subscribe


def reading[T](value: Reading[T], encode: Callable[[T], object]) -> dict:
    if isinstance(value, Failed):
        return {"state": "failed"}
    if isinstance(value, Absent):
        return {"state": "absent"}
    if isinstance(value, Checking) or value.pending:
        return {"state": "checking"}
    return {"state": "ready", "value": encode(value.value)}


def network(connection: Connection) -> dict:
    link, interface, _ = connection
    return {"online": bool(interface), "strength": link.strength}


def previews(page: Page) -> list[dict]:
    return [{**asdict(card), "origin": page.origin} for card in page.previews]


def volume(audio: Targets) -> Topic:
    """Follow only the default sink. Never publish speculative slider positions."""

    def subscribe(notify: Notify) -> Detach:
        detach_level: Detach | None = None

        def follow(inventory: Reading[Inventory]) -> None:
            nonlocal detach_level
            if detach_level:
                detach_level()
                detach_level = None
            if isinstance(inventory, Unavailable):
                notify(lambda: reading(inventory, asdict))
                return
            default = inventory.value.default
            device = audio.levels.get(default) if default else None
            if device is None:
                notify(lambda: {"state": "absent"})
            else:
                detach_level = device.subscribe(
                    lambda _: notify(lambda: reading(device.confirmed, lambda level: asdict(level)))
                )

        detach_audio = audio.subscribe(follow)

        def stop() -> None:
            detach_audio()
            if detach_level:
                detach_level()

        return stop

    return subscribe


def topics(system: SystemState, notifications: Notifications) -> dict[str, Topic]:
    sources = {
        "quiet": topic(notifications.feed.quiet, bool),
        "notifications": topic(notifications.previews.displayed, previews),
        "network": topic(system.link, lambda value: reading(value, network)),
        "capture": topic(
            system.capture_activity,
            lambda activity: {
                source.name.lower(): reading(value, bool) for source, value in activity.items()
            },
        ),
        "volume": volume(system.audio),
    }
    if system.battery:
        sources["battery"] = topic(system.battery, lambda value: reading(value, asdict))
    return sources
