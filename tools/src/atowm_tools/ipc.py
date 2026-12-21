"""One JSON request per connection to the inherited atowm socket."""

import json
import os
import socket
import time
from collections.abc import Mapping

from atowm_common.protocol import MAX_REQUEST_BYTES, NotPlaced, OutcomeUnknown


def request(data: Mapping[str, object], *, timeout: float = 50) -> object:
    path, token = os.getenv("ATOWM_SOCKET"), os.getenv("ATOWM_TOKEN")
    if not path or not token:
        raise ValueError("Run this command in an atowm application")
    message = json.dumps({**data, "token": token}).encode() + b"\n"
    if len(message) > MAX_REQUEST_BYTES:
        raise ValueError("Request too large")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        # A guest can run its startup hook before SSH has attached the viewer.
        # Wait briefly for the first bind. Never replay a submitted report.
        deadline = time.monotonic() + min(2, timeout)
        while True:
            try:
                sock.connect(path)
                break
            except FileNotFoundError:
                if token != "remote" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        try:
            sock.sendall(message)
            with sock.makefile("rb") as stream:
                line = stream.readline()
            reply: object = json.loads(line)
        except (OSError, ValueError) as error:
            raise OutcomeUnknown("Lost broker reply. Inspect state before retrying.") from error
    match reply:
        case {"error": str(error), "outcome": "unknown"}:
            raise OutcomeUnknown(error)
        case {"error": str(error), "outcome": "not_placed"}:
            raise NotPlaced(error)
        case {"error": str(error)} if len(reply) == 1:
            raise ValueError(error)
        case {"result": result} if len(reply) == 1:
            return result
        case _:
            raise OutcomeUnknown("Invalid broker reply. Inspect state before retrying.")
