import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from atowm.model import App, Catalogue, Launch, Task, View
from atowm.scopes.control import Control, Grant
from atowm_tools.ipc import request


class History(unittest.TestCase):
    def test_fresh_launch_and_exit_hook(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            shell = Mock()
            shell.activity.worktrees.branches = {d + "/work tree": "feature/review"}
            c = shell.catalogue = Catalogue(Path(d))
            home = c.add_home()
            task = Task("old", "Session", d, d, ["kitty"], pinned=True, agent=True)
            c.tasks.append(task)
            task.update("working")
            ctl = Control(Path(d) / "sock", shell, lambda f: f())
            token = ctl.grant_native(task, controller=True)["ATOWM_TOKEN"]
            ctl.prepare({"token": token, "op": "remember", "title": "First"})
            ctl.forget(task)
            c.close(task)
            with self.assertRaisesRegex(ValueError, "expired"):
                ctl.prepare({"token": token, "op": "close"})
            command = ["kitty", "demo", "--resume", "an id; $PATH", ""]
            ctl.prepare(
                {
                    "token": token,
                    "op": "remember",
                    "cwd": d + "/work tree",
                    "title": "Review",
                    "command": command,
                }
            )
            with self.assertRaisesRegex(ValueError, "expired"):
                ctl.prepare({"token": token, "op": "remember"})
            restored = Catalogue(Path(d))
            self.assertEqual(restored.tasks, [home])
            (entry,) = restored.history
            self.assertEqual(entry.branch, "feature/review")
            fresh = entry.recreate()
            self.assertNotEqual(fresh.id, task.id)
            self.assertEqual(fresh.title, "Review")
            self.assertEqual(fresh.command, command)
            self.assertEqual(fresh.cwd, d + "/work tree")
            self.assertEqual(fresh.project, d)
            self.assertTrue(fresh.agent)
            self.assertFalse(fresh.pinned or fresh.working)

    def test_migration_preserves_old_history_without_adding_closed_projects(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            c = Catalogue(Path(d))
            c.tasks = [
                Task("old", "From disk", d, d, ["foot"], status="settled"),
                Task("live", "Current", d, d, ["foot", "--custom", "vim"]),
            ]
            c.save()
            c = Catalogue(Path(d))
            (live,) = c.tasks
            self.assertEqual(c.history[0].title, "From disk")
            self.assertEqual(c.history[0].command, ["kitty"])
            self.assertEqual(live.command, ["foot", "--custom", "vim"])
            home = c.add_home()
            c.close(live)
            restored = Catalogue(Path(d))
            self.assertEqual(restored.tasks, [home])
            self.assertEqual([h.origin for h in restored.history], ["old"])
            self.assertNotIn("settled", c.file.read_text())

    def test_home_persists_and_only_explicit_history_survives_close(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "atowm"
            c = Catalogue(state)
            self.assertFalse(state.exists(), "Loading the catalogue should require no writes")
            home = c.add_home()
            c.update_task(home, "title", "Scratch")
            c.update_task(home, "pin")
            c = Catalogue(state)
            self.assertEqual(c.tasks, [home])
            self.assertFalse(c.projects)
            with self.assertRaisesRegex(ValueError, "Create another workspace"):
                c.close(home)
            self.assertEqual(Catalogue(state).tasks, [home])
            other = c.add_home()
            c.close(home)
            self.assertFalse(Catalogue(state).history)
            entry = Launch.from_task(other, command=["kitty", "vim"])
            c.remember(entry)
            c.add_home()
            c.close(other)
            self.assertEqual(Catalogue(state).history, [entry])

    def test_failed_write_keeps_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            c = Catalogue(Path(d))
            home = c.add_home()
            task = Task("one", "Title", d, d, ["kitty"])
            c.tasks.append(task)
            with patch.object(c, "save", side_effect=OSError("Disk full")):
                with self.assertRaises(OSError):
                    c.close(task)
                with self.assertRaises(OSError):
                    c.remember(Launch.from_task(task))
            self.assertEqual(c.tasks, [home, task])
            self.assertFalse(c.history)

    def test_failed_registration_leaves_no_task_project_or_partial_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            catalogue = Catalogue(Path(d))
            catalogue.projects = ["/existing"]
            catalogue.save()
            with patch("atowm.model.os.replace", side_effect=OSError("Disk full")):
                with self.assertRaises(OSError):
                    catalogue.add(Task("new", "Title", d, d, ["kitty"]), register=True)
            self.assertEqual(catalogue.projects, ["/existing"])
            self.assertFalse(catalogue.tasks)
            self.assertEqual(list(Path(d).iterdir()), [catalogue.file])
            self.assertFalse(Catalogue(Path(d)).tasks)


class Tasks(unittest.TestCase):
    def test_failed_edits_restore_shared_task_and_sidebar_preference(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            catalogue = Catalogue(Path(d))
            task = Task("one", "Terminal", d, d, ["kitty"], status="snoozed", attention="Review")
            catalogue.add(task)
            saved = Catalogue(Path(d)).tasks[0]
            with patch.object(catalogue, "save", side_effect=OSError("Disk full")):
                for action in ("pin", "activate", "title", "ack", "complete"):
                    with self.subTest(action=action), self.assertRaises(OSError):
                        catalogue.update_task(task, action, "Changed")
                    self.assertIs(catalogue.tasks[0], task)
                    self.assertEqual(task, saved)
                with self.assertRaises(OSError):
                    catalogue.set_collapsed(False)
                self.assertNotIn("collapsed", catalogue.appearance)
            catalogue.update_task(task, "activate")
            self.assertEqual(task.status, "active")
            self.assertFalse(task.attention)
            self.assertEqual(Catalogue(Path(d)).tasks, [task])

    def test_unnamed_workspaces_start_idle_and_keep_distinct_titles(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            catalogue = Catalogue(Path(d))
            project = Path(d) / "metro"
            title = catalogue.default_title(str(project), "Terminal")
            task = Task("one", title, str(project), str(project), ["kitty"])
            catalogue.add(task)
            self.assertEqual((title, task.section), ("Terminal", "Active"))
            self.assertFalse(task.working or task.attention or task.outcome or task.elapsed)
            self.assertEqual(catalogue.default_title(str(project), "Terminal"), "Terminal 2")
            self.assertEqual(catalogue.default_title(str(project), "Agent"), "Agent")
            self.assertEqual(catalogue.default_title(d, "Terminal"), "Terminal")
            task.update("title", "Fare checks")
            self.assertEqual(catalogue.default_title(str(project), "Terminal"), "Terminal")
            self.assertEqual(Launch.from_task(task).recreate().title, "Fare checks")

    def test_priorities_and_restart(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            c = Catalogue(Path(d))
            t = Task("t", "One", d, d, ["kitty"])
            c.tasks.append(t)
            for action, section in [
                ("working", "Working"),
                ("pin", "Pinned"),
                ("idle", "Pinned"),
                ("snooze", "Snoozed"),
                ("working", "Snoozed"),
                ("attention", "Pinned"),
                ("ack", "Pinned"),
                ("wake", "Pinned"),
                ("pin", "Working"),
            ]:
                t.update(action)
                self.assertEqual(t.section, section)
            c.save()
            self.assertEqual(Catalogue(Path(d)).tasks[0].section, "Active")

    def test_elapsed_units(self) -> None:
        task = Task("t", "One", "/", "/", ["kitty"], working=True, started=100.0)
        for seconds, expected in (
            (0, "0s"),
            (59.99, "59s"),
            (60, "1m"),
            (119, "1m"),
            (120, "2m"),
            (3599, "59m"),
            (3600, "1h 0m"),
            (3660, "1h 1m"),
            (90060, "25h 1m"),
        ):
            with (
                self.subTest(seconds=seconds),
                patch("atowm.model.time.monotonic", return_value=100 + seconds),
            ):
                self.assertEqual(task.elapsed, expected)
                step = 1 if seconds < 60 else 60
                next_change = 100 + (seconds // step + 1) * step
                self.assertEqual(task.elapsed_at(100 + seconds), (expected, next_change))

    def test_run_status_and_clock(self) -> None:
        with tempfile.TemporaryDirectory() as d, patch("atowm.model.time.monotonic") as now:
            c = Catalogue(Path(d))
            task = Task("t", "One", d, d, ["kitty"])
            c.tasks.append(task)
            now.return_value = 100
            task.update("working")
            now.return_value = 171
            task.update("working")
            self.assertEqual(task.elapsed, "1m")
            task.update("attention", "Approve changes")
            self.assertEqual(task.section, "Active")
            task.update("ack")
            self.assertEqual(task.section, "Working")
            now.return_value = 3761
            self.assertEqual(task.elapsed, "1h 1m")
            c.save()
            restored = Catalogue(Path(d)).tasks[0]
            self.assertEqual((restored.elapsed, restored.outcome), ("", ""))
            for result in ("complete", "stopped", "failed"):
                task.update(result)
                c.save()
                restored = Catalogue(Path(d)).tasks[0]
                self.assertEqual(
                    (restored.section, restored.elapsed, restored.outcome), ("Active", "", result)
                )
                task.update("working")
                self.assertEqual(task.outcome, "")
            task.update("idle")
            self.assertEqual((task.elapsed, task.outcome), ("", ""))

    def test_controller_lifetime_and_handoff(self) -> None:
        shell = Mock()
        shell.change.side_effect = Task.update
        with tempfile.TemporaryDirectory() as root:
            control = Control(Path(root) / "sock", shell, lambda f: f())
            task = Task("t", "One", "/", "/", [])
            first = control.grant_native(task, controller=True)["ATOWM_TOKEN"]
            second = control.grant_native(task)["ATOWM_TOKEN"]
            path = control.lock_path(task)
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_bytes(), b"")
            control.prepare({"token": first, "op": "lock"})
            control.prepare({"token": first, "op": "working"})
            with self.assertRaisesRegex(ValueError, "Another"):
                control.prepare({"token": second, "op": "lock"})
            for op in (
                "unlock",
                "idle",
                "title",
                "remember",
                "close",
                "windows",
                "capture",
                "type",
                "click",
                "key",
                "wm",
                "swap",
                "place",
                "resize",
                "tree",
                "tab",
                "split",
                "display",
            ):
                with self.subTest(op=op), self.assertRaisesRegex(ValueError, "lock required"):
                    control.prepare({"token": second, "op": op})
            control.prepare({"token": first, "op": "unlock"})
            self.assertFalse(path.exists())
            self.assertEqual(task.outcome, "stopped")
            control.prepare({"token": second, "op": "lock"})
            control.prepare({"token": second, "op": "working"})
            control.ended(task, first)
            self.assertTrue(task.working)
            self.assertNotIn(first, control.departed)
            control.ended(task, second)
            self.assertEqual(task.outcome, "stopped")
            self.assertFalse(path.exists())
            view, app = View(), App(["kitty"])
            view.root.add(app)
            agent = control.grant(task, view, view.root, app, controller=True)
            with self.assertRaisesRegex(ValueError, "expired"):
                control.prepare({"token": second, "op": "remember"})
            control.prepare({"token": agent["ATOWM_TOKEN"], "op": "complete"})
            control.revoke(app)
            self.assertEqual(task.outcome, "complete")
            self.assertFalse(path.exists())

    def test_recursive_zoom_and_grants(self) -> None:
        v = View()
        a, b, c = App(["a"]), App(["b"]), App(["c"])
        v.root.add(a)
        tile = v.root.add(b, "horizontal")
        inner = tile.add(c, "vertical")
        initial = v.root.describe()
        v.expand(tile)
        v.expand(inner)
        v.back()
        self.assertIs(v.visible, tile)
        v.back()
        self.assertEqual(v.root.describe(), initial)
        g = Grant(Task("t", "demo", "/", "/", []), v, tile, b)
        self.assertIs(g.resolve({"app": c.id}), c)
        with self.assertRaises(ValueError):
            g.resolve({"app": a.id})
        self.assertEqual(v.root.remove(0), [a, b, c])
        with self.assertRaises(ValueError):
            g.resolve({})

    def test_tab_group_respects_zoom_and_focus(self) -> None:
        view = View()
        view.root.add(App(["first"]))
        view.root.add(App(["second"]))
        child = view.root.add(App(["inner"]), "horizontal")
        view.focus = child
        self.assertIs(view.tab_group(), view.root)
        view.expand(child)
        self.assertIsNone(view.tab_group())
        child.add(App(["other"]))
        self.assertIs(view.tab_group(), child)

    def test_socket_and_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            v, a = View(), App(["kitty"])
            tile = v.root.add(App(["editor"]))
            child = tile.add(a, "horizontal")
            ctl = Control(Path(d) / "sock", Mock(), lambda f: f())
            env = ctl.grant(Task("t", "demo", d, d, []), v, child, a)
            ctl.start()
            try:
                with patch.dict(os.environ, env):
                    with self.assertRaisesRegex(ValueError, "lock required"):
                        request({"op": "tree"})
                    self.assertIsNone(request({"op": "lock"}))
                    self.assertEqual(request({"op": "tree"}), child.describe())
                    with self.assertRaisesRegex(ValueError, "native"):
                        request({"op": "place", "window": 1, "position": "left", "anchor": 2})
                    with self.assertRaisesRegex(ValueError, "native"):
                        request({"op": "tab", "anchor": 1, "command": ["kitty"]})
                    with self.assertRaisesRegex(ValueError, "workspace"):
                        request({"op": "close"})
                    ctl.revoke(a)
                    with self.assertRaisesRegex(ValueError, "expired"):
                        request({"op": "tree"})
            finally:
                ctl.close()
