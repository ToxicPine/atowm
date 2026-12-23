"""Short-lived evidence for SSH operations that can outlive their replies."""

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

type Reply = dict[str, object]

WEEK = 7 * 24 * 60 * 60
MAX_RESULTS = 4096
UNFINISHED = 30


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    # The display's RuntimeDirectory disappears with the last window. Keep
    # receipts separate, including across logout. Only mutations and requests
    # for a missing acknowledgement open this database.
    state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "atowm-remote"
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(state / "receipts.sqlite", timeout=2)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (
            session TEXT, op TEXT, key TEXT, fingerprint BLOB, created INTEGER, reply TEXT,
            PRIMARY KEY (session, op, key))""")
        yield db


def identity(session: str, op: str, key: str) -> tuple[str, str, str]:
    if op not in ("start", "close", "prepare") or not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("Invalid request ID")
    return session, op, key


def result(created: int, reply: str | None) -> Reply:
    if reply:
        return json.loads(reply)
    if time.time() - created < UNFINISHED:
        return dict(status="pending")
    return dict(status="unknown")


def lookup(session: str, op: str, key: str, *, cancel_missing: bool = False) -> Reply:
    request = identity(session, op, key)
    with database() as db:
        if cancel_missing:
            # A check can overtake the original SSH process. Reserve a missing
            # key before reporting that it is safe to start a new request.
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO receipts VALUES (?, ?, ?, ?, ?, ?)",
                    (*request, b"", int(time.time()), json.dumps(dict(status="cancelled"))),
                )
        row = db.execute(
            "SELECT created, reply FROM receipts WHERE session=? AND op=? AND key=?",
            request,
        ).fetchone()
    return result(*row) if row else dict(status="unknown")


def once(message: dict[str, str], perform: Callable[[], Reply]) -> Reply:
    """Reserve before dispatch, then commit the answer before writing to SSH."""
    request = identity(message["session"], message["op"], message["key"])
    arguments = {k: v for k, v in message.items() if k not in ("attach", "reports")}
    fingerprint = hashlib.sha256(json.dumps(arguments, sort_keys=True).encode()).digest()
    with database() as db:
        now = int(time.time())
        with db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO receipts VALUES (?, ?, ?, ?, ?, NULL)",
                (*request, fingerprint, now),
            ).rowcount
            if not inserted:
                saved, created, reply = db.execute(
                    "SELECT fingerprint, created, reply FROM receipts WHERE session=? AND op=? AND key=?",
                    request,
                ).fetchone()
                if saved != fingerprint:
                    raise ValueError("Request ID reused with different arguments")
                return result(created, reply)
            # Prune only after claiming a fresh key. Never evict the request
            # we're about to deduplicate, even at the retention limit.
            db.execute("DELETE FROM receipts WHERE created < ?", (now - WEEK,))
            db.execute(
                "DELETE FROM receipts WHERE rowid IN "
                "(SELECT rowid FROM receipts ORDER BY rowid DESC LIMIT -1 OFFSET ?) AND created < ?",
                (MAX_RESULTS, now - UNFINISHED),
            )

        # Never hold the database lock while calling systemd or Sway. A crash
        # here leaves a reservation, not permission to act on a new window.
        reply = perform()
        try:
            with db:
                db.execute(
                    "UPDATE receipts SET reply=? WHERE session=? AND op=? AND key=?",
                    (json.dumps(reply), *request),
                )
        except sqlite3.Error:
            # The reservation still prevents a replay. Give a connected
            # viewer the real answer even when we cannot save a copy.
            logging.exception("Could not save remote %s result", message["op"])
        return reply
