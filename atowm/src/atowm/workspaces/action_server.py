"""Take Action skill discovery, thread staging and plain Codex resume."""

import re
from dataclasses import dataclass
from pathlib import Path

from atowm_common import DEFAULT_TERMINAL

from atowm.codex import requests
from atowm.codex.client import Server, codex_executable, run

# Plugin names can include a namespace. Sentence punctuation isn't part of a skill.
SKILL = re.compile(r"(?<![\w$])\$([\w-]+(?:[.:][\w-]+)*)")


@dataclass(frozen=True, kw_only=True)
class ActionOptions:
    enable: bool = False
    codexHome: str | None = None
    profile: str | None = None

    def __post_init__(self) -> None:
        if self.codexHome is not None and not Path(self.codexHome).is_absolute():
            raise ValueError("takeAction.codexHome must be absolute")
        if self.profile is not None and not re.fullmatch(r"[a-zA-Z0-9_-]+", self.profile):
            raise ValueError("Invalid Take Action profile")

    def codex(self) -> list[str]:
        return [codex_executable(), *([f"--profile={self.profile}"] if self.profile else [])]

    def resume(self, session: str) -> list[str]:
        env = ["env", f"CODEX_HOME={self.codexHome}"] if self.codexHome else []
        return [DEFAULT_TERMINAL, "--", *env, *self.codex(), "resume", session]


@dataclass(frozen=True)
class Skill:
    description: str
    path: Path


async def skills(server: Server, cwd: Path) -> dict[str, Skill]:
    result = await server.call(requests.skills_list(cwds=[str(cwd)]))
    return {
        s["name"]: Skill(
            " ".join((s.get("shortDescription") or s["description"]).split()), Path(s["path"])
        )
        for group in result["data"]
        for s in group["skills"]
        if s["enabled"]
    }


def skill_hints(cwd: Path, options: ActionOptions) -> dict[str, Skill]:
    return run(cwd, lambda server: skills(server, cwd), home=options.codexHome)


def archive(cwd: Path, session: str, options: ActionOptions) -> None:
    run(
        cwd,
        lambda server: server.call(requests.thread_archive(threadId=session)),
        home=options.codexHome,
    )


def stage(
    cwd: Path, text: str, options: ActionOptions, picked: dict[str, Path] | None = None
) -> tuple[str, list[dict[str, str]]]:
    thread: str | None = None

    async def submit(server: Server) -> tuple[str, list[dict[str, str]]]:
        nonlocal thread
        await server.require_access()
        names = set(SKILL.findall(text))
        available = await skills(server, cwd) if names else {}
        for name, path in (picked or {}).items():
            if name not in available or available[name].path != path:
                raise ValueError(f"Select ${name} again for this checkout.")
        selected = [
            dict(type="skill", name=name, path=str(available[name].path))
            for name in sorted(names & available.keys())
        ]
        # The server already runs in cwd. Passing cwd again can persist trust.
        # A sandbox override would also persist into the interactive session.
        result = await server.call(requests.thread_start())
        thread = result["thread"]["id"]
        # queue/add immediately dispatches a turn on an idle thread.
        await server.call(
            requests.thread_inject_items(
                threadId=thread,
                items=[dict(type="message", role="user", content=[dict(type="input_text", text=text)])],
            )
        )
        await server.call(requests.thread_name_set(threadId=thread, name=" ".join(text.split())[:72]))
        return thread, selected

    try:
        return run(cwd, submit, home=options.codexHome)
    except Exception as error:
        # The staging connection may have died after saving the thread.
        # Its server has exited, so archive via a fresh connection.
        if thread:
            try:
                archive(cwd, thread, options)
            except (OSError, ValueError) as cleanup:
                raise ValueError(
                    f"{error} Could not archive unstarted Codex chat {thread}. {cleanup}"
                ) from error
        raise
