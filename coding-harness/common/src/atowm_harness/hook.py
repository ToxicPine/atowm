"""Reduce native command hooks to workspace events. Never return a decision."""

import json
import os
import socket
import sys
from collections.abc import Callable
from contextlib import suppress
from typing import Any


def run(event: Callable[[dict[str, Any]], tuple[str, str, str] | None]) -> None:
    if path := os.getenv("ATOWM_AGENT_HOOK"):
        with suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            if report := event(json.load(sys.stdin)):
                session, state, title = report
                line = json.dumps([session, state, " ".join(title.split())[:72]]).encode()
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(1)
                    connection.connect(path)
                    connection.sendall(line + b"\n")
                    connection.recv(1)
