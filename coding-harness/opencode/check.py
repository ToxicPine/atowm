"""Exercise the launcher with a disposable SSH transport and the packaged proxy."""

import asyncio
import base64
import http.client
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ssh
from atowm_viewer import Target

PLUGIN = Path(sys.argv.pop(1))


class Launcher(unittest.IsolatedAsyncioTestCase):
    def test_commands_and_directories(self) -> None:
        host = Target("dev", None, "/work")
        self.assertIsNone(ssh.route(host, ["--print-logs", "run", "-f", "remote.txt", "read"]))
        self.assertEqual(ssh.route(None, ["."]), (None, ["."], True))
        self.assertEqual(
            ssh.route(host, ["--prompt", "run", "my repo"]),
            (Target("dev", None, "/work/my repo"), ["--prompt", "run"], True),
        )

    async def test_local_grant_is_scoped_to_the_tui(self) -> None:
        environments = []
        spawn = asyncio.create_subprocess_exec

        async def record(*args: str, env: dict[str, str], **kwargs: object) -> asyncio.subprocess.Process:
            environments.append((args, env))
            return await spawn(sys.executable, "-c", "pass")

        with patch("asyncio.create_subprocess_exec", record), patch.dict(
            os.environ, ATOWM_TOKEN="window", ATOWM_SOCKET="/private/socket", ATOWM_TASK="",
        ):
            await ssh.interactive(None, PLUGIN, ["."])
        (service, shared), (ui, local) = environments
        self.assertEqual(service, ("opencode", "service", "start"))
        self.assertFalse(any(key.startswith("ATOWM_") for key in shared))
        self.assertEqual(ui, ("opencode", "."))
        self.assertEqual((local["ATOWM_TOKEN"], local["ATOWM_SOCKET"]), ("window", "/private/socket"))

    async def test_service_loss_replaces_forward_without_replaying_submission(self) -> None:
        requests = []
        spawn = asyncio.create_subprocess_exec
        attempts = 0

        async def service(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            headers = await reader.readuntil(b"\r\n\r\n")
            requests.append(headers.split()[0])
            # Disconnect after accepting the POST, while SSH itself stays up.
            if b"Basic " + base64.b64encode(b"opencode:2") in headers:
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
            writer.close()

        async def transport(
            *args: str, env: dict[str, str], cwd: Path | None = None, **kwargs: object,
        ) -> asyncio.subprocess.Process:
            nonlocal attempts
            self.assertFalse(any(key.startswith("ATOWM_") for key in env))
            if args[0] == "ssh":
                if "-M" in args:
                    attempts += 1
                    script = f'print(input(), "http://127.0.0.1:1234", "{attempts}", sep="\\n", flush=True); input()'
                    args = (sys.executable, "-c", script)
                else:
                    path = args[args.index("-L") + 1].split(":")[0]
                    server = await asyncio.start_unix_server(service, path)
                    self.addCleanup(server.close)
                    return await spawn(sys.executable, "-c", "pass")
            pipe = asyncio.subprocess.PIPE
            return await spawn(*args, cwd=cwd, env=env, stdin=pipe, stdout=pipe)

        env: dict[str, str] = {}
        host = Target("dev", None, "/repo")
        with tempfile.TemporaryDirectory() as tmp, patch("asyncio.create_subprocess_exec", transport):
            folder = Path(tmp)
            async with asyncio.timeout(10), ssh.backend(host, PLUGIN, folder, env, folder) as (flags, _):
                auth = base64.b64encode(f"opencode:{env['OPENCODE_PASSWORD']}".encode()).decode()

                def request(method: str) -> int:
                    client = http.client.HTTPConnection(flags[1].removeprefix("http://"), timeout=2)
                    try:
                        client.request(method, "/", headers={"Authorization": "Basic " + auth})
                        return client.getresponse().status
                    finally:
                        client.close()

                self.assertEqual(await asyncio.to_thread(request, "POST"), 502)
                while (status := await asyncio.to_thread(request, "GET")) == 502:
                    await asyncio.sleep(0.1)
                self.assertEqual(status, 200)
                self.assertEqual(requests, [b"POST", b"GET"])


if __name__ == "__main__":
    unittest.main()
