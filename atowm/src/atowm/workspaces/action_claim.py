"""Track unclaimed Take Action chats on the host using empty files named by thread ID."""

import fcntl
import logging
import time
from functools import partial
from pathlib import Path
from uuid import UUID

from atowm.codex import requests
from atowm.codex.client import Server, run
from atowm.environment import HOME, INHERITED

GRACE = 24 * 60 * 60
ROOT = Path(INHERITED.get("CODEX_HOME") or HOME / ".codex") / "atowm-staged"


def track(session: str) -> None:
    pending = ROOT / "pending"
    pending.mkdir(mode=0o700, parents=True, exist_ok=True)
    (pending / str(UUID(session))).touch(mode=0o600, exist_ok=False)


async def inspect(server: Server, session: str) -> tuple[bool, bool]:
    result = await server.call(requests.thread_read(threadId=session, includeTurns=True))
    thread = result["thread"]
    # The pinned server returns the rollout path but no archived flag.
    archived = Path(thread["path"]).parent.name == "archived_sessions"
    return archived, thread["turns"] == []


async def restore(session: str, server: Server) -> bool:
    archived, unused = await inspect(server, session)
    if archived:
        await server.call(requests.thread_unarchive(threadId=session))
    return unused


def claim(session: str) -> bool:
    """Only the first claimant may submit staged input. History always resumes."""
    pending = ROOT / "pending" / session
    archived = ROOT / "archived" / session
    if not ROOT.is_dir():
        return False
    # Keep the check, any move by Codex, and marker removal in one critical
    # section. A terminal arriving during cleanup must see its final result.
    with (ROOT / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if archived.exists():
            unused = run(HOME, partial(restore, session), timeout=5)
            pending.unlink(missing_ok=True)
            archived.unlink()
            return unused
        if not pending.exists():
            return False
        pending.unlink()
        return True


async def expire(session: str, server: Server) -> None:
    archived, unused = await inspect(server, session)
    if archived or not unused:
        return
    # Record intent first. A crash can lose the archive reply, in which case
    # restore will check the actual location before trying to move the chat.
    marker = ROOT / "archived" / session
    marker.parent.mkdir(mode=0o700, exist_ok=True)
    marker.touch(mode=0o600)
    await server.call(requests.thread_archive(threadId=session))


def collect() -> None:
    """Try one expired chat per helper invocation. Skip cleanup if another helper is busy."""
    pending = ROOT / "pending"
    if not pending.is_dir():
        return
    try:
        with (ROOT / "lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            cutoff = time.time() - GRACE
            for marker in pending.iterdir():
                if marker.stat().st_mtime > cutoff:
                    continue
                # Defer another attempt if Codex is unavailable or the process dies.
                marker.touch()
                session = str(UUID(marker.name))
                run(HOME, partial(expire, session), timeout=3)
                marker.unlink()
                break
    except (OSError, ValueError, KeyError, TypeError):
        logging.warning("Could not check an unclaimed Take Action chat", exc_info=True)
