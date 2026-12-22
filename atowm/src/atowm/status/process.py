"""Bounded system tools with untranslated output. Called on worker threads."""

import subprocess

from atowm.environment import UNTRANSLATED


def run(*args: str) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=3, env=UNTRANSLATED
    ).stdout.strip()
