from enum import IntEnum

from gi.repository import GObject

class ConnectionEncoding(IntEnum):
    RAW = 0
    DESKTOP_RESIZE = -223
    RICH_CURSOR = -239

class Connection(GObject.Object):
    def is_initialized(self) -> bool: ...
    def set_encodings(self, encodings: list[ConnectionEncoding]) -> bool: ...
