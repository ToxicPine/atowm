"""An SSH project is stored as a URI. Its cwd on this computer stays local."""

from __future__ import annotations

import ipaddress
import re
import secrets
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

TERMINAL_SESSION = re.compile("atowm-[0-9a-f]{16}")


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

    @property
    def endpoint(self) -> Target:
        """Workspaces in different directories can share the same SSH connection."""
        return Target(self.destination, self.port, "") if self.path else self

    def environment(self) -> dict[str, str]:
        # Empty means use OpenSSH configuration and the login directory respectively.
        return {
            "ATOWM_SSH_DESTINATION": self.destination,
            "ATOWM_SSH_PORT": str(self.port or ""),
            "ATOWM_REMOTE_PATH": self.path,
        }

    def ssh_args(
        self, *, terminal: bool = False, control: str = "none", probe: bool = False
    ) -> list[str]:
        args = ["ssh"]
        if self.port:
            args.extend(["-p", str(self.port)])
        if terminal:
            # Never share an interactive transport with the status indicator.
            return [
                *args,
                "-T" if probe else "-t",
                f"-oControlPath={control}",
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

    def terminal(self, reports: str = "", *, control: str = "none", session: str = "") -> list[str]:
        args = self.ssh_args(terminal=True, control=control)
        if not self.path and not reports and not session:
            return args
        if session and not TERMINAL_SESSION.fullmatch(session):
            raise ValueError("Invalid terminal session")
        # A remote command passes through the user's shell before sh.
        # Encode every byte, including quotes and shell metacharacters.
        encoded = "".join(f"\\0{byte:03o}" for byte in self.path.encode())
        script = 'if [ -n "$1" ]; then cd "$(printf "%b" "$1")" || exit 1; fi; '
        if reports:
            remote = "/tmp/atowm-" + secrets.token_hex(16)
            args[1:1] = ["-oExitOnForwardFailure=no", "-R", f"{remote}:{reports}"]
            # A resumed shell still has its original environment. Point that
            # address at this login's socket, even if the old sshd is alive.
            endpoint = remote
            link = cleanup = ""
            if session:
                endpoint = f"/tmp/{session}.reports"
                link = f" && ln -sfn {remote} {endpoint}"
                # An old attachment can finish after the next one has begun.
                cleanup = f'if [ "$(readlink {endpoint})" = {remote} ]; then rm -f {endpoint}; fi; '
            script = (
                f"cleanup() {{ {cleanup}rm -f {remote}; }}; trap cleanup EXIT; "
                f"if [ -S {remote} ] && chmod 600 {remote}{link}; then "
                f"export ATOWM_SOCKET={endpoint} ATOWM_TOKEN=remote; fi; " + script
            )
        if session:
            script += f"zmx attach {session}"
        else:
            # Logging out can return the last command's failure status. Only a
            # failed shell invocation should offer a fallback after a successful cd.
            script += '"${SHELL:-sh}" -l; case $? in 126|127) exit 126;; esac'
        args.append(f"sh -c '{script}' sh '{encoded}'")
        return args
