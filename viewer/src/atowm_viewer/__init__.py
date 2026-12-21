"""An SSH project is stored as a URI. Its cwd on this computer stays local."""

from __future__ import annotations

import ipaddress
import re
import secrets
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
            # A terminal owns its transport. A dead shared master must not
            # strand the shell or keep a reporting forward alive after logout.
            return [
                *args,
                "-t",
                "-oControlPath=none",
                "-oConnectTimeout=10",
                "-oServerAliveInterval=5",
                "-oServerAliveCountMax=2",
                "--",
                self.destination,
            ]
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

    def ssh(self, *, control: str = "none", master: bool = False) -> list[str]:
        args = self.ssh_args(control=control)
        if master:
            args[1:1] = ["-M", "-oControlPersist=no"]
        return [*args, "atowm-remote"]

    def terminal(self, reports: str = "") -> list[str]:
        args = self.ssh_args(terminal=True)
        if not self.path and not reports:
            return args
        # A remote command passes through the user's shell before sh.
        # Encode every byte, including quotes and shell metacharacters.
        encoded = "".join(f"\\0{byte:03o}" for byte in self.path.encode())
        script = 'if [ -n "$1" ]; then cd "$(printf "%b" "$1")" || exit 1; fi; '
        if reports:
            remote = "/tmp/atowm-" + secrets.token_hex(16)
            args[1:1] = ["-oExitOnForwardFailure=no", "-R", f"{remote}:{reports}"]
            script = (
                f"if [ -S {remote} ] && chmod 600 {remote}; then "
                f'trap "rm -f {remote}" EXIT; '
                f"export ATOWM_SOCKET={remote} ATOWM_TOKEN=remote; fi; " + script
            )
        # Logging out can return the last command's failure status. Only a
        # failed shell invocation should offer a fallback after a successful cd.
        script += '"${SHELL:-sh}" -l; case $? in 126|127) exit 126;; esac'
        args.append(f"sh -c '{script}' sh '{encoded}'")
        return args
