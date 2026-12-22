"""0.47: rows and profiles of agents this version does not know (a newer sampan wrote them) are read around, written back as they
were, shown, and never started, sent to, stopped, renamed or removed."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sampan import adopt, catalog, channel_local, cli, doctor, folders, registry, send, session_run, status, switch_many
from sampan.registry import RegistryError, Row, load_foreign, load_rows, write_rows
from sampan.save import cmd_save
from sampan.status import State
from sampan.ui import actions
from tests.fakes import FakeRunner, cp, pane_line, ps_line
from tests.helpers import TOML, make_env

NOW = "2026-12-22T10:00:00+00:00"
A = "11111111-1111-4111-8111-111111111111"
KNOWN = {"tmux": "mine", "id": "aaaa1111-0000-4000-8000-000000000001", "agent": "claude", "profile": "alice", "session_id": A, "cwd": "/c", "state": "active"}
FOREIGN = {"tmux": "ag", "id": "bbbb2222-0000-4000-8000-000000000002", "agent": "antigravity", "profile": "g", "session_id": "not a uuid", "cwd": 7,
           "state": "active", "pid": "text", "newer": {"deep": [1, None]}}


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = make_env(Path(tempfile.mkdtemp()))
        self.path = self.cfg.registry_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.put(KNOWN, FOREIGN)

    def put(self, *sessions, **header):
        self.path.write_text(json.dumps({"version": 3, **header, "sessions": list(sessions)}))

    def raw(self, name="ag"):
        return next(s for s in json.loads(self.path.read_text())["sessions"] if s["tmux"] == name)

    def write(self, rows):
        write_rows(self.path, rows, NOW, self.cfg.state_dir / "history")

    def tmux(self, *names, comm="claude"):
        run = FakeRunner()
        run.on(["tmux", "-u", "list-panes"], cp(out="".join(pane_line(n, f"%{i}", 100 + i, comm, "/c") + "\n" for i, n in enumerate(names))))
        run.on(["tmux", "list-panes"], cp(out="".join(pane_line(n, f"%{i}", 100 + i, comm, "/c") + "\n" for i, n in enumerate(names))))
        run.on(["ps", "-A"], cp(out="".join(ps_line(100 + i, 1, comm, comm) + "\n" for i, _n in enumerate(names))))
        return run


class RegistryTest(Base):
    def test_the_rest_of_the_file_is_read_and_the_row_written_back_as_it_was(self):
        self.put(KNOWN, FOREIGN, machine="m", later_header=[1])
        rows = load_rows(self.path)
        self.assertEqual([r.tmux for r in rows], ["mine"])
        rows[0].cwd = "/elsewhere"
        self.write(rows)
        self.assertEqual(self.raw(), FOREIGN)
        self.assertEqual((self.raw("mine")["cwd"], json.loads(self.path.read_text())["later_header"]), ("/elsewhere", [1]))
        self.assertEqual(json.loads(self.path.read_text())["version"], registry.VERSION)
        self.write([])  # every row of ours gone: the other one stays
        self.assertEqual(self.raw(), FOREIGN)

    def test_a_row_that_takes_its_name_is_refused_and_nothing_written(self):
        before = self.path.read_text()
        with self.assertRaisesRegex(RegistryError, "ag"):
            self.write([Row("ag", "claude", "alice", A, "/c")])
        self.assertEqual(self.path.read_text(), before)

    def test_a_row_that_can_hardly_be_read_is_still_carried(self):
        odd = {"agent": "zz", "tmux": ["x"], "state": 5}
        self.put(KNOWN, odd)
        self.write(load_rows(self.path))
        self.assertIn(odd, json.loads(self.path.read_text())["sessions"])
        self.assertEqual((load_foreign(self.path)[0].tmux, load_foreign(self.path)[0].state), ("", "active"))

    def test_a_file_that_cannot_be_read_back_is_not_written_over(self):
        rows, before = load_rows(self.path), self.path.read_text()
        with mock.patch.object(Path, "read_text", side_effect=OSError("busy")), self.assertRaisesRegex(RegistryError, "沒有寫入"):
            self.write(rows)
        self.assertEqual(self.path.read_text(), before)

    def test_the_same_name_twice_is_a_broken_file_said_at_the_read(self):
        self.put(KNOWN, {**FOREIGN, "tmux": "mine"})
        with self.assertRaisesRegex(RegistryError, "mine"):
            load_rows(self.path)

    def test_missing_or_broken_file(self):
        self.assertEqual(load_foreign(self.path.parent / "none.json"), [])
        self.path.write_text("{")
        self.assertEqual(load_foreign(self.path), [])
        with self.assertRaises(RegistryError):
            load_rows(self.path)


class NothingReachesItTest(Base):
    """Whatever a person or an agent asks: no key, no start, no change of the row."""

    def tearDown(self):
        self.assertEqual(self.raw(), FOREIGN)

    def refused(self, fn, run=None):
        said, run = [], run or self.tmux("ag", "mine")
        rc = fn(run, said.append)
        self.assertNotEqual(rc, 0, said)
        self.assertEqual(run.sent_keys(), [])
        self.assertIn("不支援", "\n".join(map(str, said)))

    def test_by_name_or_id_every_command_says_so(self):
        for ref in ("ag", FOREIGN["id"], FOREIGN["id"][:8]):
            said = []
            self.assertIsNone(cli._resolve_refs(self.cfg, [ref], said.append))
            self.assertIn("antigravity", said[0])
        self.assertEqual(cli._resolve_refs(self.cfg, ["mine"], print), ["mine"])

    def test_stop_rename_and_new(self):
        self.refused(lambda run, out: session_run.cmd_stop(self.cfg, run, out, names=("ag",), sleep=lambda s: None))
        self.refused(lambda run, out: session_run.cmd_rename(self.cfg, run, out, "ag", "b"))
        self.refused(lambda run, out: session_run.cmd_rename(self.cfg, run, out, "mine", "ag"))
        self.assertIn("不支援", session_run.check_new(self.cfg, FakeRunner().on(["tmux"], cp(1)), "ag", "claude:alice", tempfile.gettempdir()))

    def test_the_screen_and_a_batch_switch_say_so(self):
        rows = status.status_rows(self.cfg, self.tmux("ag", "mine"))
        self.refused(lambda run, out: actions._forget(self.cfg, run, out, mock.Mock(side_effect=AssertionError), "ag", mock.Mock()))
        self.refused(lambda run, out: actions._retire(self.cfg, run, out, None, "ag", rows, mock.Mock(), mock.Mock(), None))
        go, skip = switch_many.plan(self.cfg, rows, ["ag"], "work")
        self.assertEqual((go, skip[0][0]), ([], "ag"))
        self.assertIn("不支援", skip[0][1])

    def test_a_local_channel_membership_is_not_deleted(self):
        store = mock.Mock()
        store.local_member.return_value = {"channel": "c", "membership_id": "m"}
        v = channel_local._member_problem(self.cfg, store, channel_local._registry(self.cfg), FOREIGN["id"], "m", "c", None)
        self.assertIsNotNone(v)
        store.local_del_member.assert_not_called()

    def test_stop_without_names_leaves_its_session_alone(self):
        run = self.tmux("ag")  # even when a claude runs in it
        session_run.cmd_stop(self.cfg, run, lambda s: None, sleep=lambda s: None)
        self.assertEqual(run.sent_keys(), [])

    def test_a_claude_in_its_session_is_not_registered_over_it(self):
        said = []
        cmd_save(self.cfg, self.tmux("ag", "mine"), said.append)
        self.assertEqual([r.tmux for r in load_rows(self.path)], ["mine"])

    def test_status_shows_it_and_nothing_can_be_sent(self):
        for run in (self.tmux("ag", "mine"), FakeRunner().on(["tmux"], cp(1, err="error connecting: permission denied"))):
            row = next(r for r in status.status_rows(self.cfg, run) if r.name == "ag")
            self.assertEqual((row.agent, row.state, row.registry), ("antigravity", State.UNSUPPORTED, "active"))
            self.assertTrue(send.target_problem(row, "ag"))

    def test_adopt_does_not_take_its_name(self):
        self.assertIn("ag", adopt._taken(self.cfg, FakeRunner().on(["tmux"], cp(1)), print, ()))


class NotALeftoverTest(Base):
    def test_folders_keep_its_place(self):
        def place(t):
            folders.add(t, "work")
            folders.place_session(t, "ag", "work")
            folders.place_session(t, "mine", "work")
        folders.edit(self.cfg.state_dir, place)
        folders.edit(self.cfg.state_dir, lambda t: folders.add(t, "other"))
        folders.edit(self.cfg.state_dir, lambda t, _rows: folders.add(t, "third"), with_rows=True)
        self.assertEqual(folders.load(self.cfg.state_dir).sessions.get("ag"), "work")

    def test_the_service_directory_does_not_say_gone(self):
        entry = {"x": {"session": FOREIGN["id"], "session_id": "", "provides": "p"}}
        with mock.patch.object(catalog, "load", return_value=entry):
            got = catalog.listing(self.cfg, load_rows(self.path))
        self.assertEqual(got[0]["state"], "unsupported")

    def test_doctor_names_it_and_the_profile(self):
        cfg = dataclasses.replace(self.cfg, foreign_profiles={"g": "antigravity"})
        checks = doctor._foreign(cfg)
        self.assertEqual([c.level for c in checks], ["info", "info"])
        self.assertIn("ag（antigravity）", checks[0].title)
        self.put(KNOWN)
        self.assertEqual(doctor._foreign(self.cfg), [])


class ConfigTest(unittest.TestCase):
    def test_its_name_is_taken_and_the_file_stays(self):
        cfg = make_env(Path(tempfile.mkdtemp()), TOML + '\n[profiles.g]\nagent = "antigravity"\nwhatever = 1\n')
        self.assertEqual(cfg.foreign_profiles, {"g": "antigravity"})
        before, said = cfg.path.read_text(), []
        from sampan.profile_ops import cmd_profile_rename
        self.assertNotEqual(cmd_profile_rename(cfg, FakeRunner(), said.append, "work", "g"), 0)
        self.assertEqual(cfg.path.read_text(), before)

    def test_a_refused_registry_write_takes_the_config_edit_back(self):
        from sampan.profile_ops import cmd_profile_rename
        cfg = make_env(Path(tempfile.mkdtemp()))
        cfg.registry_path.parent.mkdir(parents=True, exist_ok=True)
        cfg.registry_path.write_text(json.dumps({"version": 3, "sessions": [{**KNOWN, "profile": "work"}]}))
        before = cfg.path.read_text()
        with mock.patch("sampan.registry.write_rows", side_effect=RegistryError("讀不回來")):
            self.assertNotEqual(cmd_profile_rename(cfg, FakeRunner(), lambda s: None, "work", "new"), 0)
        self.assertEqual(cfg.path.read_text(), before)


if __name__ == "__main__":
    unittest.main()
