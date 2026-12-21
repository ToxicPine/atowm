"""An SSH project is stored as a URI. Its cwd on this computer stays local."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit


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

    def environment(self) -> dict[str, str]:
        # Empty means use OpenSSH configuration and the login directory respectively.
        return {
            "ATOWM_SSH_DESTINATION": self.destination,
            "ATOWM_SSH_PORT": str(self.port or ""),
            "ATOWM_REMOTE_PATH": self.path,
        }

    def ssh_args(self, *, terminal: bool = False) -> list[str]:
        args = ["ssh"]
        if self.port:
            args.extend(["-p", str(self.port)])
        if terminal:
            return [*args, "-t", "--", self.destination]
        return [
            *args,
            "-T",
            "-a",
            "-x",
            "-oBatchMode=yes",
            "-oControlPath=none",
            "-oClearAllForwardings=yes",
            "-oConnectTimeout=6",
            "-oServerAliveInterval=5",
            "-oServerAliveCountMax=2",
            "--",
            self.destination,
        ]

    def ssh(self, *, terminal: bool = False) -> list[str]:
        args = self.ssh_args(terminal=terminal)
        if terminal:
            if self.path:
                # A TTY needs stdin. Encode the path as one shell-independent
                # argument, including for accounts whose login shell is Nu.
                args.append("atowm-remote --shell-path " + self.path.encode().hex())
            return args
        return [*args, "atowm-remote"]
