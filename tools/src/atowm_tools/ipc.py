"""One JSON request per connection to the inherited atowm socket."""

import json
import os
import socket
from collections.abc import Mapping

from atowm_common.protocol import MAX_REQUEST_BYTES


def request(data: Mapping[str, object], *, timeout: float = 50) -> object:
    path, token = os.getenv("ATOWM_SOCKET"), os.getenv("ATOWM_TOKEN")
    if not path or not token:
        raise ValueError("Run this command in an atowm application")
    message = json.dumps({**data, "token": token}).encode() + b"\n"
    if len(message) > MAX_REQUEST_BYTES:
        raise ValueError("Request too large")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall(message)
        with sock.makefile("rb") as stream:
            line = stream.readline()
    if not line:
        raise ValueError("atowm closed the connection without replying")
    reply: object = json.loads(line)
    match reply:
        case {"error": str(error)}:
            raise ValueError(error)
        case {"result": result}:
            return result
        case _:
            raise ValueError("Invalid reply from atowm")
