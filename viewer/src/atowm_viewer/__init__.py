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

    def ssh_args(self, *, terminal: bool = False, control: str = "none") -> list[str]:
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
            f"-oControlPath={control}",
            "-oClearAllForwardings=yes",
            "-oConnectTimeout=6",
            "-oServerAliveInterval=3",
            "-oServerAliveCountMax=2",
            "--",
            self.destination,
        ]

    def ssh(self, *, control: str = "none") -> list[str]:
        return [*self.ssh_args(control=control), "atowm-remote"]

    def terminal(self) -> list[str]:
        args = self.ssh_args(terminal=True)
        if self.path:
            # A remote command passes through the user's shell before sh.
            # Encode every byte, including quotes and shell metacharacters.
            encoded = "".join(f"\\0{byte:03o}" for byte in self.path.encode())
            args.append(
                """sh -c 'cd "$(printf "%b" "$1")" || exit 1; exec "${SHELL:-sh}" -l' """
                + f"sh '{encoded}'"
            )
        return args
