"""Session readings. Subscribe and publish on the main context only."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Checking:
    message: str = "Checking…"


@dataclass(frozen=True)
class Absent:
    """Only a successful enumeration can establish absence."""

    message: str


@dataclass(frozen=True)
class Failed:
    message: str
    detail: str = ""


@dataclass(frozen=True)
class Ready[T]:
    value: T
    pending: bool = False


Unavailable = Checking | Absent | Failed
type Reading[T] = Unavailable | Ready[T]


class State[T]:
    def __init__(self) -> None:
        self.current: Reading[T] = Checking()
        self.listeners: dict[Callable[[Reading[T]], None], None] = {}

    def subscribe(self, listener: Callable[[Reading[T]], None]) -> Callable[[], None]:
        self.listeners[listener] = None
        listener(self.current)

        def unsubscribe() -> None:
            self.listeners.pop(listener, None)

        return unsubscribe

    def publish(self, reading: Reading[T]) -> None:
        if reading == self.current:
            return
        self.current = reading
        for listener in tuple(self.listeners):
            if listener in self.listeners:
                listener(reading)
