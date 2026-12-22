"""Held plugins whose files are not what the marketplace has, and plugins a pin does not hold (0.48)."""
import json
import os
import unittest
from pathlib import Path

from sampan.doctor import _plugins
from sampan.plugin_apply import apply_changes, update_plugins
from sampan.plugin_content import compare
from sampan.plugin_view import Change
from sampan.plugins import status_lines
from tests.claude_plugins import market, sha
from tests.test_pin_sync import NEW, OLD, OTHER, SAME, TOOLS, Base, M

EXT = sha("ext")


class CompareTest(Base):
    def setUp(self):
        super().setUp()
        self.pins(my_plugins=OLD)
        self.sync()
        self.installed = Path(self.state().paths[TOOLS])
        self.source = self.work / "plugins/marketplaces" / M / "plugins/tools"

    def verdict(self):
        return compare(self.cfg.profiles["work"], self.state(), TOOLS).state

    def doctor(self):
        return [(c.level, c.title) for c in _plugins(self.cfg) if c.title.startswith("work") and "tools" in c.title]

    def test_same_whatever_commit_is_recorded(self):
        self.assertEqual(self.verdict(), "same")
        f = self.work / "plugins/installed_plugins.json"
        f.write_text(f.read_text().replace(OLD, NEW))
        self.assertEqual((self.verdict(), self.doctor()), ("same", []))

    def test_less_changed_more(self):
        (self.installed / "log.txt").write_text("x")
        self.assertEqual(self.verdict(), "extra")
        self.assertEqual([level for level, _t in self.doctor()], ["warn"])
        (self.installed / "body.md").write_text("changed")
        self.assertEqual(self.verdict(), "differs")
        (self.installed / "body.md").unlink()
        self.assertEqual(self.verdict(), "differs")
        self.assertEqual([level for level, _t in self.doctor()], ["fail"])

    def test_ignored(self):
        for n in ("__pycache__", ".in_use", "node_modules"):
            (self.installed / n).mkdir()
            (self.installed / n / "x").write_text("x")
        self.assertEqual(self.verdict(), "same")

    def test_links(self):
        shared = self.source.parent / "shared"
        shared.mkdir()
        (shared / "s.txt").write_text("s")
        os.symlink("body.md", self.source / "inside")
        os.symlink("../shared/s.txt", self.source / "file")
        os.symlink("../shared", self.source / "dir")
        os.symlink("body.md", self.installed / "inside")
        (self.installed / "file").write_text("s")
        (self.installed / "dir").mkdir()
        (self.installed / "dir/s.txt").write_text("s")
        self.assertEqual(self.verdict(), "same")
        (self.installed / "dir/s.txt").write_text("t")
        self.assertEqual(self.verdict(), "differs")
        os.symlink("/etc/hosts", self.source / "out")
        self.assertEqual(self.verdict(), "unknown")

    def test_source_that_leaves_the_clone(self):
        f = self.work / "plugins/marketplaces" / M / ".claude-plugin/marketplace.json"
        f.write_text(market(M, ("tools", "../../..")))
        self.assertEqual(self.verdict(), "unknown")

    def test_same_version_other_content(self):
        self.pins(my_plugins=SAME)
        self.assertEqual(self.sync(), 1)
        self.assertIn(f"env CLAUDE_CONFIG_DIR={self.work} claude plugin uninstall {TOOLS} --scope user --keep-data", self.text())
        self.assertEqual([level for level, _t in self.doctor()], ["fail"])

    def test_default_profile_clears_the_variable(self):
        self.sync(profile="alice")
        self.pins(my_plugins=SAME)
        self.assertEqual(self.sync(profile="alice"), 1)
        self.assertIn(f"env -u CLAUDE_CONFIG_DIR claude plugin install {TOOLS}", self.text())

    def test_old_folder_used_again(self):
        self.pins(my_plugins=NEW)
        self.assertEqual(self.sync(), 0)
        self.pins(my_plugins=SAME)
        self.assertEqual(self.sync(), 1)
        self.assertEqual((self.state().commits[TOOLS], self.body()), (SAME, "old"))  # the record says it is right

    def test_unpin_looks_too(self):
        self.repos[0].head = SAME
        self.pins()
        self.assertEqual(self.sync(unpin=(M,)), 1)
        self.assertIn("版本號相同時", self.text())


class OutsideTest(Base):
    """tools lives in another repo."""

    def use(self, source):
        for files in self.repos[0].commits.values():
            files[".claude-plugin/marketplace.json"] = market(M, ("tools", source, "3"), ("other", "./plugins/other"))

    def test_with_a_commit(self):
        self.use({"source": "url", "url": "https://h/x.git", "sha": EXT})
        self.pins(my_plugins=OLD)
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual(compare(self.cfg.profiles["work"], self.state(), TOOLS).state, "recorded")
        f = self.work / "plugins/installed_plugins.json"
        f.write_text(f.read_text().replace(EXT, NEW))
        self.assertEqual(compare(self.cfg.profiles["work"], self.state(), TOOLS).state, "differs")

    def test_floating(self):
        for source in ({"source": "url", "url": "https://h/x.git"}, {"source": "url", "url": "https://h/x\x1b[31m.git", "ref": "dev"}):
            with self.subTest(source=source):
                self.setUp()
                self.use(source)
                self.sync()
                self.pins(my_plugins=OLD)
                self.assertEqual(self.sync(), 0, self.out)
                self.assertFalse([w for w in self.words() if TOOLS in w])
                self.assertIn(f"update {OTHER} --scope user", self.words())
                self.assertIn("鎖了也沒用", self.text())
                self.assertNotIn("\x1b", self.text())
                self.assertIn("鎖了也沒用：tools", "\n".join(status_lines(self.cfg)))
                self.assertEqual([c.level for c in _plugins(self.cfg) if TOOLS in c.title and c.title.startswith("work")], ["warn"])
                self.assertEqual(self.sync(only=(TOOLS,)), 0)
                self.assertIn(f"update {TOOLS} --scope user", self.words())

    def test_floating_is_not_installed_unasked(self):
        self.use({"source": "url", "url": "https://h/x.git"})
        self.pins(my_plugins=OLD)
        self.assertEqual(self.sync(), 1)
        self.assertEqual(set(self.state().installed), {OTHER})
        self.assertEqual(self.sync(only=(TOOLS,)), 0)
        self.assertIn(TOOLS, self.state().installed)

    def test_not_held_is_as_before(self):
        self.use({"source": "url", "url": "https://h/x.git"})
        self.assertEqual(self.sync(), 0)
        self.assertNotIn("鎖了也沒用", self.text() + "\n".join(status_lines(self.cfg)) + json.dumps([c.title for c in _plugins(self.cfg)]))

    def test_screen(self):
        self.use({"source": "url", "url": "https://h/x.git"})
        self.pins(my_plugins=OLD)
        self.sync(only=(TOOLS,))
        for pids, runs in ((None, False), ([TOOLS], True)):
            self.run_.calls.clear()
            self.out.clear()
            update_plugins(self.cfg, self.run_, self.out.append, pids)
            self.assertEqual(f"update {TOOLS} --scope user" in self.words(), runs)
            self.assertIn("鎖了也沒用", self.text())
        ip = self.work / "plugins/installed_plugins.json"
        ip.write_text('{"version": 2, "plugins": {}}')
        self.out.clear()
        apply_changes(self.cfg, self.run_, self.out.append, TOOLS, [Change("work", True, True, False)], stamp=lambda: "S")
        self.assertIn("裝的是它現在的最新版", self.text())


if __name__ == "__main__":
    unittest.main()
