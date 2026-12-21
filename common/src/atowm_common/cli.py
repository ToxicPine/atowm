"""Command-line usage and runtime errors are a single JSON line on stderr."""

import argparse
import json
import sys
from typing import Never


def fail(message: str, code: int = 1, *, outcome: str | None = None) -> Never:
    reply = {"error": message}
    if outcome:
        reply["outcome"] = outcome
    print(json.dumps(reply), file=sys.stderr)
    raise SystemExit(code)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        fail(message, 2)
