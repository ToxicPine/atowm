"""Small projections of the existing session readings, independent of bar widgets."""

from collections.abc import Callable
from dataclasses import asdict

from atowm.notifications.center import Notifications
from atowm.notifications.previews import Page
from atowm.reading import Absent, Checking, Failed, Reading
from atowm.session.events import Detach, Topic
from atowm.status.network import Connection
from atowm.status.state import SystemState


def topic[T](subscribe: Callable[[Callable[[T], None]], Detach], encode: Callable[[T], object]) -> Topic:
    return lambda notify: subscribe(lambda value: notify(lambda: encode(value)))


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
    return [{**asdict(card), "output": page.output} for card in page.previews]


def topics(system: SystemState, notifications: Notifications) -> dict[str, Topic]:
    sources = {
        "quiet": topic(notifications.feed.quiet.subscribe, bool),
        "notifications": topic(notifications.previews.displayed.subscribe, previews),
        "network": topic(system.link.subscribe, lambda value: reading(value, network)),
        "capture": topic(
            system.capture_activity.subscribe,
            lambda activity: {
                source.name.lower(): reading(value, bool) for source, value in activity.items()
            },
        ),
        "volume": topic(system.audio.subscribe_default_level, lambda value: reading(value, asdict)),
    }
    if system.battery:
        sources["battery"] = topic(system.battery.subscribe, lambda value: reading(value, asdict))
    return sources
