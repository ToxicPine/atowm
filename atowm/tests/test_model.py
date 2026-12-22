import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from atowm.model import Catalogue, Launch, Task, Timer
from atowm.scopes.control import Control
from atowm_tools.ipc import request


class History(unittest.TestCase):
    def test_search_cache_is_local_to_a_launch_and_never_saved(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            catalogue = Catalogue(Path(d))
            cwd = str(Path.home() / "Straße" / "build")
            entry = Launch("one", "Résultats", "", cwd, ["kitty", "λ"], branch="Topic")
            self.assertIn("résultats", entry.search_name)
            self.assertIn("topic", entry.search_name)
            self.assertEqual(entry.search_locations, "~/strasse/build")
            catalogue.remember(entry)
            data = json.loads(catalogue.file.read_text())
            self.assertEqual(set(data["history"][0]), set(Launch.__dataclass_fields__))
            self.assertEqual(Catalogue(Path(d)).history, [entry])
            updated = Launch("one", "Changed", "", "/tmp/other", ["kitty"])
            catalogue.remember(updated)
            self.assertEqual(catalogue.history, [updated])
            self.assertEqual(updated.search_locations, "/tmp/other")

    def test_saved_history_tracks_edits_reordering_and_failed_writes(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            catalogue = Catalogue(Path(d))
            first = Launch("a", 'A "title"', "", d, ["one"])
            second = Launch("b", "第二", "", d, ["two"])
            catalogue.remember(first)
            catalogue.remember(second)
            with patch.object(Launch, "persisted", side_effect=AssertionError):
                catalogue.set_collapsed(True)
            first.command.append("new argument")
            catalogue.save()
            self.assertEqual(Catalogue(Path(d)).history, catalogue.history)
            catalogue.history.reverse()
            catalogue.save()
            self.assertEqual(Catalogue(Path(d)).history, [first, second])
            with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
                catalogue.remember(Launch("a", "Unsaved", "", d, []))
            catalogue.save()
            self.assertEqual(Catalogue(Path(d)).history, [first, second])

    def test_fresh_launch_and_exit_hook(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            shell = Mock()
            shell.activity.worktrees.branch.side_effect = lambda cwd: (
                "feature/review" if cwd == d + "/work tree" else ""
            )
            c = shell.catalogue = Catalogue(Path(d))
            home = c.add_home()
            task = Task("old", "Session", d, d, ["kitty"], pinned=True)
            c.tasks.append(task)
            task.update("working")
            ctl = Control(Path(d) / "sock", shell, lambda f: f())
            token = ctl.grant(task)["ATOWM_TOKEN"]
            ctl.prepare(dict(op="lock", token=token))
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
            self.assertFalse(fresh.pinned or fresh.working)

    def test_former_agent_entries_load_as_ordinary_workspaces(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            c = Catalogue(Path(d))
            home = c.add_home()
            c.remember(Launch.from_task(home))
            saved = json.loads(c.file.read_text())
            for group in ("tasks", "history"):
                saved[group][0]["agent"] = True
            c.file.write_text(json.dumps(saved))
            reopened = Catalogue(Path(d))
            self.assertEqual(reopened.tasks, c.tasks)
            self.assertEqual(reopened.history, c.history)
            reopened.save()
            self.assertTrue(reopened.tasks[0].is_home)
            self.assertNotIn('"agent"', c.file.read_text())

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
        task = Task("t", "One", "/", "/", ["kitty"], run=Timer(100.0, 1700000000))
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

    def test_status_keeps_attention_independent_of_run_state(self) -> None:
        task = Task("t", "One", "/", "/", ["kitty"])
        base = {"title": "One", "pinned": False, "snoozed": False}
        self.assertEqual(task.snapshot(), {**base, "state": {"kind": "idle"}})
        with patch("atowm.model.time.time", return_value=1700000000.75):
            task.update("working")
        working = {**base, "state": {"kind": "working", "started_at": 1700000000}}
        self.assertEqual(task.snapshot(), working)
        task.update("working")
        task.update("attention", "Approve changes")
        self.assertEqual(task.snapshot(), {**working, "attention": "Approve changes"})
        task.update("ack")
        self.assertEqual(task.snapshot(), working)
        for result in ("complete", "failed", "stopped", "idle"):
            task.update("working")
            task.update("attention", "Review")
            task.update(result)
            expected = {**base, "state": {"kind": result}}
            self.assertEqual(task.snapshot(), {**expected, "attention": "Review"})
            task.update("ack")
            self.assertEqual(task.snapshot(), expected)

    def test_legacy_catalogue_restores_only_the_outcome(self) -> None:
        task = Task("t", "One", "/", "/", ["kitty"], run="failed")
        raw = dict(task.persisted(), working=False, started=None)
        self.assertEqual(raw["outcome"], "failed")
        self.assertNotIn("run", raw)
        self.assertEqual(Task.restored(raw), task)
        raw.update(outcome="working", working=True, started=123)
        self.assertEqual(Task.restored(raw).run, "idle")

    def test_run_rollback_and_restart(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            catalogue = Catalogue(Path(d))
            task = catalogue.add_home()
            catalogue.update_task(task, "working")
            catalogue.update_task(task, "attention", "Review")
            running = task.snapshot()
            with patch.object(catalogue, "save", side_effect=OSError("Disk full")):
                with self.assertRaises(OSError):
                    catalogue.update_task(task, "failed")
            self.assertEqual(task.snapshot(), running)
            restored = Catalogue(Path(d)).tasks[0]
            self.assertEqual(restored.snapshot(), {**running, "state": {"kind": "idle"}})
            catalogue.update_task(task, "failed")
            self.assertEqual(Catalogue(Path(d)).tasks[0].snapshot(), task.snapshot())
            catalogue.update_task(task, "working")
            self.assertEqual(Catalogue(Path(d)).tasks[0].snapshot(), restored.snapshot())

    def test_shared_reports_keep_one_timer_and_independent_attention(self) -> None:
        shell = Mock()
        shell.change.side_effect = Task.update
        with tempfile.TemporaryDirectory() as root:
            control = Control(Path(root) / "sock", shell, lambda f: f())
            task = Task("t", "One", "/", "/", [])
            a, b, other = (control.grant(task)["ATOWM_TOKEN"] for _ in range(3))

            def share(token: str, state: str, value: str = "") -> object:
                return control.prepare(dict(op="share", token=token, state=state, value=value))

            control.prepare(dict(op="lock", token=other))
            with self.assertRaisesRegex(ValueError, "Another"):
                share(a, "working")
            control.prepare(dict(op="unlock", token=other))
            self.assertEqual(share(a, "working"), "owner")
            timer = task.run
            self.assertEqual(share(b, "working", "Approve?"), "member")
            share(a, "working", "Question?")
            self.assertEqual((task.section, task.attention), ("Active", "Question?"))
            share(a, "complete")
            self.assertEqual(task.attention, "Approve?")
            control.prepare(dict(op="ack", token=b))
            self.assertIs(task.run, timer)
            self.assertEqual((task.section, task.attention), ("Working", ""))
            share(b, "complete")
            self.assertEqual(task.outcome, "complete")
            share(a, "failed")
            share(b, "working")
            self.assertTrue(task.working)
            share(b, "complete")
            self.assertEqual(task.outcome, "failed")
            share(a, "working", "Review")
            task.update("activate")
            control.dismiss(task)
            share(b, "working")
            self.assertEqual(task.attention, "")
            for op in ("title", "remember", "close", "windows", "key", "lock"):
                with self.subTest(op=op), self.assertRaises(ValueError):
                    control.prepare(dict(op=op, token=b))
            with self.assertRaises(ValueError):
                control.prepare(dict(op="unlock", token=other))
            share(b, "working", "Input?")
            share(other, "working", "Also waiting")
            control.ended(task, other)
            self.assertTrue(task.working)
            self.assertEqual(task.attention, "Input?")
            control.ended(task, a)
            self.assertEqual(control.owners[task.id], b)
            self.assertTrue(control.lock_path(task).exists())
            self.assertEqual(task.attention, "Input?")
            self.assertNotIn(a, control.departed)
            self.assertEqual(share(b, "working"), "owner")
            with self.assertRaisesRegex(ValueError, "expired"):
                share(a, "complete")
            share(b, "working", "Approval")
            control.prepare(dict(op="unlock", token=b))
            self.assertEqual((task.outcome, task.attention), ("stopped", ""))
            self.assertFalse(control.lock_path(task).exists())
            self.assertFalse(control.shared)
            control.prepare(dict(op="lock", token=b))

    def test_controller_lifetime_and_handoff(self) -> None:
        shell = Mock()
        shell.change.side_effect = Task.update
        with tempfile.TemporaryDirectory() as root:
            control = Control(Path(root) / "sock", shell, lambda f: f())
            task = Task("t", "One", "/", "/", [])
            first = control.grant(task)["ATOWM_TOKEN"]
            second = control.grant(task)["ATOWM_TOKEN"]
            path = control.lock_path(task)
            self.assertFalse(path.exists())
            control.prepare({"token": first, "op": "lock"})
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_bytes(), b"")
            control.prepare({"token": first, "op": "lock"})
            control.prepare({"token": first, "op": "working"})
            with self.assertRaisesRegex(ValueError, "Another"):
                control.prepare({"token": second, "op": "lock"})
            for op in (
                "unlock",
                "status",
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
                "scroll",
                "drag",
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
            successor = control.grant(task)["ATOWM_TOKEN"]
            control.prepare({"token": successor, "op": "lock"})
            with self.assertRaisesRegex(ValueError, "expired"):
                control.prepare({"token": second, "op": "remember"})
            control.prepare({"token": successor, "op": "complete"})
            control.forget(task)
            self.assertEqual(task.outcome, "complete")
            self.assertFalse(path.exists())

    def test_socket_and_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            shell = Mock()
            shell.window_request.return_value = {"id": 42}
            task = Task("t", "demo", d, d, [])
            ctl = Control(Path(d) / "sock", shell, lambda f: f())
            env = ctl.grant(task)
            ctl.start()
            try:
                with patch.dict(os.environ, env):
                    with self.assertRaisesRegex(ValueError, "lock required"):
                        request({"op": "tree"})
                    self.assertIsNone(request({"op": "lock"}))
                    self.assertEqual(request({"op": "tree"}), {"id": 42})
                    task.update("title", "Renamed")
                    task.update("pin")
                    task.update("snooze")
                    self.assertEqual(
                        request({"op": "status"}),
                        {"title": "Renamed", "pinned": True, "snoozed": True, "state": {"kind": "idle"}},
                    )
                    shell.change.assert_not_called()
                    ctl.forget(task)
                    with self.assertRaisesRegex(ValueError, "expired"):
                        request({"op": "tree"})
            finally:
                ctl.close()
