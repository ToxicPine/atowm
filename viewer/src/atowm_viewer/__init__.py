"""An SSH project is stored as a URI. Its cwd on this computer stays local."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import quote, unquote, urlsplit


def ssh_environment() -> dict[str, str]:
    # Even an overbroad SendEnv must not forward the viewer's controller grant.
    return {k: v for k, v in os.environ.items() if not k.startswith("ATOWM_")}


@dataclass(frozen=True)
class Target:
    destination: str
    port: int | None
    path: str

    @classmethod
    def parse(cls, uri: str) -> Target:
        if not uri.startswith("ssh://") or any(not c.isprintable() for c in uri):
            raise ValueError("Use ssh://[user@]host[:port][/directory]")
        parts = urlsplit(uri)
        match = re.fullmatch(
            r"([\w.][\w.-]*@)?([\w.][\w.-]*|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?", parts.netloc, re.ASCII
        )
        if not match or parts.port == 0 or "?" in uri or "#" in uri:
            raise ValueError("Use ssh://[user@]host[:port][/directory]")
        user, host = match.groups("")
        if host.startswith("["):
            host = str(ipaddress.IPv6Address(host[1:-1]))
        path = unquote(parts.path, errors="strict")
        if any(not c.isprintable() for c in path):
            raise ValueError("Invalid remote directory")
        return cls(user + host, parts.port, path)

    @classmethod
    def from_environment(cls) -> Target | None:
        destination = os.getenv("ATOWM_SSH_DESTINATION")
        if not destination:
            return None
        port = os.getenv("ATOWM_SSH_PORT")
        path = os.getenv("ATOWM_REMOTE_PATH", "")
        if port and (not port.isdecimal() or not 0 < int(port) < 65536):
            raise ValueError("Invalid SSH port")
        target = cls(destination, int(port) if port else None, path)
        if cls.parse(target.uri) != target:
            raise ValueError("Invalid SSH destination or remote directory")
        return target

    @property
    def endpoint(self) -> Target:
        """Workspaces in different directories can share the same SSH connection."""
        return Target(self.destination, self.port, "") if self.path else self

    @property
    def host(self) -> str:
        return self.destination.rpartition("@")[2]

    @property
    def folder(self) -> str:
        return (PurePosixPath(self.path).name or "/") if self.path else "Home"

    @property
    def uri(self) -> str:
        port = f":{self.port}" if self.port else ""
        user, sep, host = self.destination.rpartition("@")
        if ":" in host:
            host = f"[{host}]"
        return f"ssh://{user}{sep}{host}{port}{quote(self.path)}"

    def environment(self) -> dict[str, str]:
        # Empty means use OpenSSH configuration and the login directory respectively.
        return {
            "ATOWM_SSH_DESTINATION": self.destination,
            "ATOWM_SSH_PORT": str(self.port or ""),
            "ATOWM_REMOTE_PATH": self.path,
        }

    def ssh_args(
        self,
        *options: str,
        control: str = "none",
        command: str | None = None,
        mode: Literal["batch", "probe", "interactive"] = "batch",
    ) -> list[str]:
        """Background jobs are noninteractive. A terminal probe can still authenticate."""
        args = ["ssh", *options]
        if self.port:
            args.extend(["-p", str(self.port)])
        args.append("-t" if mode == "interactive" else "-T")
        # A configured RemoteCommand conflicts with any explicit command.
        # Keep it for a plain interactive login only.
        if command is not None or mode != "interactive":
            args.append("-oRemoteCommand=none")
        if mode == "batch":
            args.extend(["-a", "-x", "-oBatchMode=yes", "-oClearAllForwardings=yes"])
        return [
            *args,
            f"-oControlPath={control}",
            "-oConnectTimeout=6" if mode == "batch" else "-oConnectTimeout=10",
            "-oServerAliveInterval=3" if mode == "batch" else "-oServerAliveInterval=5",
            "-oServerAliveCountMax=2",
            "--",
            self.destination,
            *([command] if command is not None else []),
        ]

    def ssh(self, *, control: str = "none", master: bool = False) -> list[str]:
        options = ["-M", "-oControlPersist=no"] if master else []
        return self.ssh_args(*options, control=control, command="atowm-remote")
