"""Run against the sway, swaymsg and kitty on PATH in a fresh headless session."""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any


def nodes(tree: dict[str, Any]) -> list[dict[str, Any]]:
    return [tree] + [node for child in tree["nodes"] for node in nodes(child)]


def stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class Focus(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        runtime = Path(tmp.name)
        self.env = dict(
            os.environ,
            XDG_RUNTIME_DIR=tmp.name,
            WLR_BACKENDS="headless",
            WLR_RENDERER="pixman",
            WLR_LIBINPUT_NO_DEVICES="1",
            LIBGL_ALWAYS_SOFTWARE="1",
        )
        for key in ("SWAYSOCK", "I3SOCK", "DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
            self.env.pop(key, None)
        config = runtime / "config"
        config.write_text("xwayland disable\nfocus_follows_mouse no\nswaybg_command -\n")
        host = subprocess.Popen(["sway", "-c", str(config)], env=self.env)
        self.addCleanup(stop, host)
        for _ in range(200):
            ipc = next(runtime.glob("sway-ipc.*.sock"), None)
            display = next((p for p in runtime.glob("wayland-*") if p.is_socket()), None)
            if ipc and display:
                self.env.update(SWAYSOCK=str(ipc), WAYLAND_DISPLAY=display.name)
                break
            self.assertIsNone(host.poll(), "Sway exited during startup")
            time.sleep(0.025)
        else:
            self.fail("No compositor sockets")
        self.a = self.launch()
        self.b = self.launch()

    def msg(self, *args: str) -> bytes:
        return subprocess.check_output(["swaymsg", "-r", *args], env=self.env, timeout=4)

    def tree(self) -> list[dict[str, Any]]:
        return nodes(json.loads(self.msg("-t", "get_tree")))

    def launch(self) -> int:
        client = subprocess.Popen(
            ["kitty", "--config", "NONE", "sleep", "60"], env=self.env, stderr=subprocess.DEVNULL
        )
        self.addCleanup(stop, client)
        for _ in range(200):
            for node in self.tree():
                if node.get("pid") == client.pid and node["focused"]:
                    return node["id"]
            self.assertIsNone(client.poll(), "Kitty exited during startup")
            time.sleep(0.025)
        self.fail("Window did not map")

    def group(self) -> dict[str, Any]:
        return next(n for n in self.tree() if self.a in [c["id"] for c in n["nodes"]])

    def test_split(self) -> None:
        self.msg("layout tabbed")
        self.assertEqual(self.group()["focus"][0], self.b)
        self.msg("workspace 2")
        self.msg(f"[con_id={self.b}] split v")
        parent = self.group()
        wrapper = parent["nodes"][1]
        self.assertEqual(wrapper["nodes"][0]["id"], self.b)
        self.assertEqual(parent["focus"][0], wrapper["id"], "split selected a different tab")

    def test_swap(self) -> None:
        self.msg("layout tabbed")
        self.assertEqual(self.group()["focus"][0], self.b)
        # A final tree snapshot alone would miss the transient activation.
        with subprocess.Popen(
            ["swaymsg", "-r", "-m", "-t", "subscribe", '["window","workspace","tick"]'],
            env=self.env,
            stdout=subprocess.PIPE,
        ) as events:
            try:
                assert events.stdout
                self.assertTrue(json.loads(events.stdout.readline())["first"])
                self.msg(f"swap container with con_id {self.a}")
                self.msg("-t", "send_tick", "end")
                for line in events.stdout:
                    event = json.loads(line)
                    if event.get("payload") == "end":
                        break
                    self.assertNotEqual(event.get("change"), "focus", "swap sent a focus event")
                else:
                    self.fail("Subscription closed before the end tick")
            finally:
                stop(events)
        self.assertEqual([c["id"] for c in self.group()["nodes"]], [self.b, self.a])
        self.assertEqual(self.group()["focus"][0], self.b)

    def test_swap_across_parents(self) -> None:
        self.msg("split v")
        self.msg("workspace 2")
        self.msg(f"[con_id={self.b}] swap container with con_id {self.a}")
        self.assertEqual(self.group()["layout"], "splitv")
        self.assertEqual([n["name"] for n in self.tree() if n["focused"]], ["2"])

    def test_swap_from_empty_workspace(self) -> None:
        self.msg("workspace 2")
        self.msg(f"[con_id={self.b}] swap container with con_id {self.a}")
        self.assertEqual([c["id"] for c in self.group()["nodes"]], [self.b, self.a])
        self.assertEqual([n["name"] for n in self.tree() if n["focused"]], ["2"])


if __name__ == "__main__":
    unittest.main()
