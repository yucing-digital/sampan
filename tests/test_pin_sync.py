"""`sampan plugins sync` with [pins]: moving a marketplace, undoing a move that failed, --unpin; and the screen's actions."""
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sampan import cli
from sampan.config import load_config
from sampan.doctor import _plugins
from sampan.marketplace_view import MarketChange
from sampan.plugin_apply import apply_changes, apply_market, check_latest, update_markets, update_plugins
from sampan.plugin_view import Change, snapshot
from sampan.plugins import cmd_sync, read_state
from tests.claude_plugins import Claude, Repo, files, sha
from tests.fakes import FakeRunner, cp
from tests.helpers import TOML, make_env

M, REPO, TOOLS, OTHER = "my-plugins", "owner/my-plugins", "tools@my-plugins", "other@my-plugins"
OLD, NEW, SAME = sha("old"), sha("new"), sha("same")
LIST = TOML.replace('plugins = ["tools@my-plugins"]', 'plugins = ["tools@my-plugins", "other@my-plugins"]')


def upstream():
    def at(version, body):
        return files(M, {"tools": (version, body), "other": ("1.0.0", "o")})
    return [Repo(M, REPO, {OLD: at("1.0.0", "old"), NEW: at("2.0.0", "new"), SAME: at("1.0.0", "changed")},
                 head=NEW, tags={"v1": OLD}),
            Repo("claude-plugins-official", "anthropics/claude-plugins-official",
                 {OLD: files("claude-plugins-official", {"superpowers": (None, "x")})}, head=OLD)]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = make_env(self.tmp, LIST)
        self.work = self.cfg.home / ".claude-profiles" / "work"
        self.run_ = FakeRunner(strict=True)
        self.repos = upstream()
        self.claude = Claude(self.cfg, self.run_, self.repos)
        self.out = []

    def pins(self, **refs):
        self.cfg.path.write_text(LIST + "\n[pins]\n" + "".join(f'"{k.replace("_", "-")}" = "{v}"\n' for k, v in refs.items()))
        self.cfg = load_config(self.cfg.path, home=self.cfg.home, state_dir=self.cfg.state_dir)
        self.claude.cfg = self.cfg

    def sync(self, **kw):
        self.out.clear()
        self.run_.calls.clear()
        return cmd_sync(self.cfg, self.run_, self.out.append, **{"profile": "work", **kw})

    def text(self):
        return "\n".join(self.out)

    def state(self):
        return read_state(self.cfg.profiles["work"])

    def settings(self):
        return json.loads((self.work / "settings.json").read_text())

    def write_settings(self, change):
        s = self.settings()
        change(s)
        (self.work / "settings.json").write_text(json.dumps(s))

    def refs(self):
        st = self.state()
        return st.known.get(M, {}).get("ref"), st.declared.get(M, {}).get("ref")

    def backups(self):
        return sorted(self.work.glob("settings.json.bak-sampan-*"))

    def body(self, pid=TOOLS):
        return (Path(self.state().paths[pid]) / "body.md").read_text()

    def words(self):
        return [" ".join(c["args"][2:]) for c in self.run_.calls]

    def no_remove(self):
        self.assertFalse([c for c in self.words() if "remove" in c or "uninstall" in c])


class MoveTest(Base):
    def test_pin_change_unpin(self):
        for declared in (True, False):
            with self.subTest(declared=declared):
                self.setUp()
                self.assertEqual(self.sync(), 0)

                def forget():
                    if not declared:
                        self.write_settings(lambda s: s.pop("extraKnownMarketplaces"))
                forget()
                self.pins(my_plugins=OLD)
                self.assertEqual(self.sync(), 0, self.out)
                self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "old"))
                self.assertIn(f"  來源 {M}：沒鎖 → {OLD[:7]}", self.text())
                self.no_remove()
                forget()
                self.pins(my_plugins=NEW)
                self.assertEqual(self.sync(), 0, self.out)
                self.assertEqual((self.refs(), self.body()), ((NEW, NEW), "new"))
                self.pins(my_plugins=OLD)
                self.sync()
                self.pins()
                forget()
                self.assertEqual(self.sync(unpin=(M,)), 0, self.out)
                self.assertEqual((self.refs(), self.body()), ((None, None), "new"))
                self.no_remove()
                self.assertEqual([c.level for c in _plugins(self.cfg) if c.title.startswith("work")], [])

    def test_again_changes_nothing(self):
        self.pins(my_plugins=OLD)
        self.sync()
        before = (self.work / "settings.json").read_bytes()
        self.assertEqual(self.sync(), 0)
        self.assertIn("  沒有變動", self.out)
        self.assertEqual(((self.work / "settings.json").read_bytes(), self.backups()), (before, []))

    def test_new_profile_is_added_at_the_pin(self):
        self.pins(my_plugins=OLD)
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.words()[0], f"marketplace add {REPO}#{OLD}")
        self.assertEqual(self.body(), "old")

    def test_declared_only(self):
        for ref in ({}, {"ref": NEW}):
            self.setUp()
            (self.work / "settings.json").write_text(json.dumps(
                {"extraKnownMarketplaces": {M: {"source": {"source": "github", "repo": REPO, **ref}}}}))
            self.pins(my_plugins=OLD)
            self.assertEqual(self.sync(), 0, self.out)
            self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "old"))

    def test_repairs_a_mismatch(self):
        self.sync()
        self.write_settings(lambda s: s["extraKnownMarketplaces"][M]["source"].update(ref=OLD))
        before = self.refs()
        self.assertEqual(self.sync(), 1)  # not in [pins]: nobody guesses
        self.assertIn("不一致", self.text())
        self.assertEqual((self.refs(), self.words()), (before, []))
        self.pins(my_plugins=OLD)
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "old"))

    def test_line_taken_out_of_pins_stays_held(self):
        self.pins(my_plugins=OLD)
        self.sync()
        self.pins()
        self.assertEqual(self.sync(), 0)
        self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "old"))
        self.assertIn(f"--unpin {M}", self.text())

    def test_missing_declaration_is_written(self):
        self.pins(my_plugins=OLD)
        self.sync()
        self.write_settings(lambda s: s.pop("extraKnownMarketplaces"))
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.refs(), (OLD, OLD))

    def test_registered_but_not_used_follows_without_an_install(self):
        self.pins(claude_plugins_official="v9")
        self.claude.repos["claude-plugins-official"].tags["v9"] = OLD
        self.run_.on(["git"], cp(0, f"{OLD}\trefs/tags/v9\n"))
        self.work.joinpath("plugins").mkdir(parents=True)
        (self.work / "plugins/known_marketplaces.json").write_text(json.dumps(
            {"claude-plugins-official": {"source": {"source": "github", "repo": "anthropics/claude-plugins-official"}}}))
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual(self.state().known["claude-plugins-official"]["ref"], "v9")
        self.assertFalse([w for w in self.words() if "superpowers" in w])
        self.assertFalse([c for c in _plugins(self.cfg) if c.title.startswith("work")])

    def test_settings_keep_everything_else(self):
        self.sync()
        path = self.work / "settings.json"
        real = self.tmp / "real.json"

        def more(s):
            s["zz"] = "中文"
            s["extraKnownMarketplaces"][M]["autoUpdate"] = True
            s["extraKnownMarketplaces"]["x"] = {"source": {"source": "github", "repo": "x/y"}}
        self.write_settings(more)
        path.rename(real)
        path.symlink_to(real)
        real.chmod(0o640)
        raw = real.read_bytes()
        self.pins(my_plugins=OLD)
        self.sync()
        s = self.settings()
        self.assertTrue(path.is_symlink())
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o640)
        self.assertEqual((s["zz"], s["extraKnownMarketplaces"][M]["autoUpdate"], "x" in s["extraKnownMarketplaces"], s["enabledPlugins"][TOOLS]),
                         ("中文", True, True, True))
        self.assertEqual([b.read_bytes() for b in sorted(self.tmp.glob("real.json.bak-sampan-*"))], [raw])

    def test_url_spelling_is_kept(self):
        url = "https://github.com/owner/my-plugins.git"
        self.repos[0].source = url
        for f, key in ((self.work / "plugins/known_marketplaces.json", None), (self.work / "settings.json", "extraKnownMarketplaces")):
            f.parent.mkdir(parents=True, exist_ok=True)
            entry = {M: {"source": {"source": "git", "url": url}}}
            f.write_text(json.dumps({key: entry} if key else entry))
        self.pins(my_plugins=OLD)
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual(self.words()[0], f"marketplace add {url}#{OLD}")

    def test_auto_update_of_known_is_mentioned(self):
        self.sync()
        f = self.work / "plugins/known_marketplaces.json"
        d = json.loads(f.read_text())
        d[M]["autoUpdate"] = True
        f.write_text(json.dumps(d))
        self.pins(my_plugins=OLD)
        self.sync()
        self.assertIn("自動更新（開）", self.text())

    def test_wrong_pin_touches_nothing_of_it(self):
        self.sync()
        self.pins(my_plugins="abc1234")
        self.assertEqual(self.sync(), 1)
        self.assertEqual(self.words(), [])
        self.cfg.path.write_text("pins = 1\n" + LIST)
        self.cfg = load_config(self.cfg.path, home=self.cfg.home, state_dir=self.cfg.state_dir)
        self.assertEqual(self.sync(profile=None), 1)
        self.assertEqual(self.words(), [])


class TagTest(Base):
    def refs_say(self, text, rc=0, err=""):
        self.run_.on(["git"], cp(rc, text, err))

    def test_tag(self):
        self.refs_say(f"{NEW}\tHEAD\n{SAME}\trefs/tags/v1\n{OLD}\trefs/tags/v1^{{}}\n")
        self.pins(my_plugins="v1")
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual((self.refs(), self.body()), (("v1", "v1"), "old"))
        self.run_.calls.clear()
        self.assertEqual(self.sync(), 0)
        self.assertFalse([1 for c in self.run_.calls if c["args"][0] == "git"])  # only when it moves

    def test_refused_before_anything_is_written(self):
        self.sync()
        before = (self.work / "settings.json").read_bytes()
        for text, rc, word in ((f"{NEW}\trefs/heads/v1\n", 0, "是分支"), (f"{NEW}\trefs/heads/v1\n{NEW}\trefs/tags/v1\n", 0, "是分支"),
                               ("", 0, "沒有 v1"), ("", 128, "查不到")):
            self.refs_say(text, rc, "fatal: nope")
            self.pins(my_plugins="v1")
            self.assertEqual(self.sync(), 1)
            self.assertIn(word, self.text())
            self.assertEqual(((self.work / "settings.json").read_bytes(), [w for w in self.words() if not w.startswith("core")]), (before, []))

    def test_branch_that_got_in_another_way_blocks(self):
        self.pins(my_plugins="main")
        self.claude_add("main")
        self.assertEqual(self.sync(), 1)
        self.assertIn("是分支", self.text())
        self.assertFalse([w for w in self.words() if w.startswith("install")])

    def claude_add(self, ref):
        self.run_(["claude", "plugin", "marketplace", "add", f"{REPO}#{ref}"], env={"CLAUDE_CONFIG_DIR": str(self.work)})

    def test_branch_put_by_hand_is_followed(self):
        self.claude_add("main")
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual(self.body(), "new")


class FailTest(Base):
    def setUp(self):
        super().setUp()
        self.sync()
        f = self.work / "settings.json"
        f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n") + b" ")
        self.raw = f.read_bytes()
        self.pins(my_plugins=OLD)

    def now(self):
        return (self.work / "settings.json").read_bytes()

    def fail(self, fn):
        self.claude.hooks["marketplace add"] = fn

    def test_failed_add_puts_the_bytes_back(self):
        self.fail(lambda a, d: cp(1, "", "https://bot:secret@host boom"))
        self.assertEqual(self.sync(), 1)
        self.assertEqual((self.now(), self.refs(), self.body()), (self.raw, (None, None), "new"))
        self.assertIn("已還原", self.text())
        self.assertNotIn("secret", self.text())
        self.assertFalse([w for w in self.words() if w.startswith("update")])
        self.assertEqual([b.read_bytes() for b in self.backups()], [self.raw])

    def test_entry_is_missing_not_wrong_while_adding(self):
        seen = []
        self.fail(lambda a, d: seen.append(json.loads((d / "settings.json").read_text())["extraKnownMarketplaces"]) or cp(1))
        self.sync()
        self.assertEqual(seen, [{}])

    def test_someone_else_writes_meanwhile(self):
        def other_key(a, d):
            self.write_settings(lambda s: s.update(model="x"))
            return cp(1)
        self.fail(other_key)
        self.sync()
        self.assertEqual((self.settings()["model"], self.refs()), ("x", (None, None)))
        self.assertIn(M, self.settings()["extraKnownMarketplaces"])

        def same_entry(a, d):
            self.write_settings(lambda s: s["extraKnownMarketplaces"].update({M: {"source": {"source": "github", "repo": "a/b"}}}))
            return cp(1)
        self.fail(same_entry)
        self.sync()
        self.assertEqual(self.settings()["extraKnownMarketplaces"][M]["source"]["repo"], "a/b")

    def test_failed_after_known_was_written(self):
        def half(a, d):
            self.claude.do_marketplace_add(d, a[4])
            self.write_settings(lambda s: s["extraKnownMarketplaces"].pop(M))
            return cp(1, "", "late")
        self.fail(half)
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "old"))

    def test_ok_but_elsewhere_is_a_failure(self):
        self.fail(lambda a, d: cp(0))
        self.assertEqual(self.sync(), 1)
        self.assertEqual(self.now(), self.raw)

    def test_clone_changed_known_did_not(self):
        def clone_only(a, d):
            self.claude.clone(d, self.repos[0], OLD)
            return cp(1, "", "disk")
        self.fail(clone_only)
        self.assertEqual(self.sync(), 1)
        self.assertEqual(self.claude.head(self.work, M), NEW)
        self.claude.hooks["marketplace update"] = lambda a, d: cp(1, "", "net")
        self.assertEqual(self.sync(), 1)
        self.assertIn("來源目錄已經換過", self.text())

    def test_clone_off_its_ref_is_repaired_or_reported(self):
        self.sync()
        self.claude.clone(self.work, self.repos[0], NEW)
        self.assertTrue([c for c in _plugins(self.cfg) if "是分支" in c.title or "來源目錄" in c.title])
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual((self.claude.head(self.work, M), self.body()), (OLD, "old"))

    def test_ctrl_c(self):
        def stop(a, d):
            raise KeyboardInterrupt
        self.fail(stop)
        with self.assertRaises(KeyboardInterrupt):
            self.sync()
        self.assertEqual(self.now(), self.raw)

    def test_killed_in_between(self):
        self.write_settings(lambda s: s["extraKnownMarketplaces"].pop(M))  # what kill -9 leaves
        self.assertEqual(self.sync(), 0, self.out)
        self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "old"))

    def test_plugin_update_fails_then_goes_on(self):
        self.claude.hooks["update"] = lambda a, d: cp(1, "", "net")
        self.assertEqual(self.sync(), 1)
        self.assertEqual((self.refs(), self.body()), ((OLD, OLD), "new"))
        del self.claude.hooks["update"]
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.body(), "old")

    def test_broken_settings_are_not_written(self):
        for text in ("{", "[]", '{"extraKnownMarketplaces": []}'):
            (self.work / "settings.json").write_text(text)
            if text == "{":
                self.assertEqual(self.sync(), 1)
                self.assertEqual(((self.work / "settings.json").read_text(), self.backups(), self.words()), (text, [], []))

    def test_other_profiles_go_on(self):
        self.fail(lambda a, d: cp(1, "", "boom") if d == self.work else None)
        self.assertEqual(self.sync(profile=None), 1)
        self.assertEqual(read_state(self.cfg.profiles["alice"]).known[M]["ref"], OLD)

    def test_unwritable_folder(self):
        self.work.chmod(0o500)
        self.addCleanup(self.work.chmod, 0o700)
        self.assertEqual(self.sync(), 1)
        self.assertEqual((self.now(), self.words()), (self.raw, []))

    def test_cannot_put_back(self):
        def lock(a, d):
            self.work.chmod(0o500)
            return cp(1)
        self.addCleanup(self.work.chmod, 0o700)
        self.fail(lock)
        self.assertEqual(self.sync(), 1)
        self.assertIn("沒能放回去", self.text())
        self.assertIn("bak-sampan-", self.text())

    def test_put_back_replaces_an_entry_that_says_something_else(self):
        """A failed add may have written its own entry with the new ref: the old one is what must be there."""
        from sampan.pin_move import Settings
        self.sync()
        s = Settings(self.cfg.profiles["work"])
        taken = s.take_out(M)
        self.write_settings(lambda d: d["extraKnownMarketplaces"].__setitem__(M, {"source": {"source": "github", "repo": REPO, "ref": NEW}}))
        s.put_back(M, taken)
        self.assertEqual(self.settings()["extraKnownMarketplaces"][M], taken[0])


class BranchPinTest(Base):
    def test_a_branch_in_pins_is_not_followed_by_the_screen(self):
        from sampan import pins
        self.sync()
        profile = self.cfg.profiles["work"]
        known = profile.config_dir / "plugins" / "known_marketplaces.json"
        data = json.loads(known.read_text())
        data[M]["source"]["ref"] = "main"
        known.write_text(json.dumps(data))
        self.write_settings(lambda d: d["extraKnownMarketplaces"][M]["source"].__setitem__("ref", "main"))
        self.pins(my_plugins="main")
        git = pins.clone_dir(profile, M) / ".git"
        git.mkdir(parents=True, exist_ok=True)
        (git / "HEAD").write_text("ref: refs/heads/main\n")
        self.assertIn("是分支", pins.behind(self.cfg, self.state(), M, profile))


class UnpinTest(Base):
    def test_refused(self):
        self.pins(my_plugins=OLD)
        self.sync()
        for kw, word in (({"unpin": (M,)}, "[pins] 還有"), ({"unpin": ("gone",)}, "沒有 gone"), ({"unpin": (M,), "prune": True}, "--prune")):
            self.assertEqual(self.sync(**kw), 2)
            self.assertIn(word, self.text())
            self.assertEqual(self.words(), [])
        self.pins(my_plugins="abc1234")
        self.assertEqual(self.sync(unpin=(M,)), 2)

    def test_not_held(self):
        self.sync()
        self.assertEqual(self.sync(unpin=(M,)), 0)
        self.assertIn("本來就沒鎖", self.text())
        self.assertEqual(self.words(), [])

    def test_only_that_marketplace(self):
        self.pins(my_plugins=OLD)
        self.sync(profile="alice")
        self.pins()
        self.assertEqual(self.sync(profile="alice", unpin=(M,)), 0)
        self.assertFalse([w for w in self.words() if "official" in w])

    def test_person_only(self):
        from sampan.person import needs_person
        parser = cli.build_parser()
        ask = lambda *a: needs_person("plugins", parser.parse_args(["plugins", "sync", *a]))  # noqa: E731
        self.assertEqual(ask("--unpin", M), "sampan plugins sync --unpin")
        self.assertIsNone(ask())
        self.assertIsNone(ask("--unpin", M, "--dry-run"))


class OnlyTest(Base):
    """--only works with and without [pins]; it is what a release of one plugin is rolled out with."""

    def test_without_pins(self):
        self.repos[0].head = OLD
        self.sync(profile=None)
        self.repos[0].head = NEW
        official = json.dumps(read_state(self.cfg.profiles["alice"]).known["claude-plugins-official"])
        self.assertEqual(self.cfg.pins, {})
        self.assertEqual(self.sync(profile=None, only=(TOOLS,)), 0)
        self.assertEqual(self.words(), [f"marketplace update {M}", f"update {TOOLS} --scope user"] * 2)
        self.assertEqual(self.body(), "new")
        alice = read_state(self.cfg.profiles["alice"])
        self.assertEqual((alice.installed[TOOLS], json.dumps(alice.known["claude-plugins-official"])), ("2.0.0", official))
        self.assertEqual((self.state().commits[OTHER], self.refs(), self.backups()), (OLD, (None, None), []))

    def test_without_pins_through_the_command(self):
        self.repos[0].head = OLD
        self.sync()
        self.repos[0].head = NEW
        self.run_.calls.clear()
        args = cli.build_parser().parse_args(["plugins", "sync", "--profile", "work", "--only", TOOLS, "--only", TOOLS])
        with mock.patch("sampan.runner.run", self.run_), mock.patch.object(cli, "out", self.out.append):
            self.run_.on(["tmux"], cp(1))
            self.assertEqual(cli._dispatch(self.cfg, args), 0)
        self.assertEqual([" ".join(c["args"][2:]) for c in self.run_.called(["claude"])], [f"marketplace update {M}", f"update {TOOLS} --scope user"])
        self.assertEqual(self.body(), "new")

    def test_two(self):
        self.sync()
        self.sync(only=(TOOLS, OTHER))
        self.assertEqual(len(self.words()), 3)

    def test_installs_when_missing(self):
        self.assertEqual(self.sync(only=(TOOLS,)), 0)
        self.assertEqual(set(self.state().installed), {TOOLS})

    def test_with_a_pin_the_others_stay(self):
        self.sync()
        self.pins(my_plugins=OLD)
        before = self.state()
        self.assertEqual(self.sync(only=(TOOLS,)), 0)
        after = self.state()
        self.assertEqual((self.body(), after.commits[OTHER], after.paths[OTHER]), ("old", before.commits[OTHER], before.paths[OTHER]))
        self.assertIn(f"同來源的 {OTHER} 還停在", self.text())

    def test_other_pins_wait(self):
        self.sync(profile="alice")
        self.pins(claude_plugins_official=OLD)
        self.sync(profile="alice", only=(TOOLS,))
        self.assertFalse([w for w in self.words() if "official" in w])

    def test_not_listed(self):
        self.assertEqual(self.sync(only=("x@y",)), 2)
        self.assertEqual(self.sync(only=("superpowers@claude-plugins-official",)), 2)
        self.assertEqual(self.words(), [])
        self.assertEqual(self.sync(profile=None, only=("superpowers@claude-plugins-official",)), 0)
        self.assertIn("清單沒有指定的 plugin", self.text())

    def test_not_together(self):
        for kw in ({"prune": True}, {"unpin": (M,)}):
            self.assertEqual(self.sync(only=(TOOLS,), **kw), 2)
        self.assertEqual(self.words(), [])


class ScreenTest(Base):
    def apply(self, *changes, pid=TOOLS):
        self.out.clear()
        self.run_.calls.clear()
        return apply_changes(self.cfg, self.run_, self.out.append, pid, list(changes), stamp=lambda: "S")

    def test_install_adds_the_marketplace_at_the_pin(self):
        self.pins(my_plugins=OLD)
        res = self.apply(Change("work", True, True, True))
        self.assertEqual((res.changed, self.words()[0], self.body()), (["work"], f"marketplace add {REPO}#{OLD}", "old"))

    def test_install_stops_when_the_add_landed_on_a_branch(self):
        self.pins(my_plugins="main")
        from sampan import pins as pins_mod
        with mock.patch.object(pins_mod, "off_ref", return_value="main 是分支，內容會變，不算鎖住；請改成 tag 或 commit"):
            res = self.apply(Change("work", True, True, True))
        self.assertEqual(res.failed.keys(), {"work"})
        self.assertFalse([w for w in self.words() if w.startswith("install")])

    def test_install_before_the_sync_is_refused(self):
        self.sync()
        self.pins(my_plugins=OLD)
        res = self.apply(Change("alice", True, True, True), Change("work", True, True, False), pid=OTHER)
        self.assertEqual((res.changed, list(res.failed)), (["alice"], ["work"]))
        self.assertIn("先跑 sampan plugins sync", res.failed["work"])
        self.assertIn("[pins]\n", self.cfg.path.read_text())  # a save leaves the table as it is

    def test_wrong_pins_stop_install_and_add(self):
        self.pins(my_plugins="abc1234")
        self.assertEqual(list(self.apply(Change("work", True, True, True)).failed), ["work"])
        apply_market(self.cfg, self.run_, self.out.append, lambda _p: "", M, [MarketChange("work", True, ())], source=REPO)
        self.assertEqual(self.words(), [])

    def test_add_marketplace(self):
        self.pins(my_plugins=OLD)
        apply_market(self.cfg, self.run_, self.out.append, lambda _p: "", M, [MarketChange("work", True, ())], source=REPO)
        self.assertEqual(self.refs(), (OLD, OLD))

    def test_new_source_says_when_it_is_pinned(self):
        self.pins(my_plugins=OLD)
        apply_market(self.cfg, self.run_, self.out.append, lambda _p: "", None, [MarketChange("work", True, ())], source=REPO)
        self.assertIn("先跑 sampan plugins sync", self.text())

    def test_updates_wait_for_the_sync(self):
        self.sync()
        self.pins(my_plugins=OLD)
        for action in (lambda: update_plugins(self.cfg, self.run_, self.out.append), lambda: update_plugins(self.cfg, self.run_, self.out.append, [TOOLS]),
                       lambda: update_markets(self.cfg, self.run_, self.out.append),
                       lambda: check_latest(self.cfg, self.run_, self.out.append, snapshot(self.cfg))):
            self.out.clear()
            self.run_.calls.clear()
            action()
            self.assertEqual(self.words(), [])
            self.assertIn("先跑 sampan plugins sync", self.text())
        self.sync()
        self.run_.calls.clear()
        update_plugins(self.cfg, self.run_, self.out.append)
        self.assertTrue(self.run_.calls)
        self.assertEqual(self.body(), "old")

    def test_removing_the_source_leaves_a_config_that_loads(self):
        self.pins(claude_plugins_official="v1")
        text = self.cfg.path.read_text().replace('claude-plugins-official = "anthropics/claude-plugins-official"\n', "", 1) \
            .replace(', "superpowers@claude-plugins-official"', "")
        self.cfg.path.write_text(text)
        self.assertEqual(load_config(self.cfg.path, home=self.cfg.home).pins, {"claude-plugins-official": "v1"})


if __name__ == "__main__":
    unittest.main()


class ReviewTwoTest(Base):
    """What the second review (dispatch dd54) found."""

    def test_names_from_upstream_are_cleaned(self):
        from sampan.plugin_content import _names, floating_source
        bad = "a\x1b[2K\x1b[1A\x1b]0;x\x07b.md"
        for text in (_names([bad]), floating_source({"url": bad}), floating_source({"url": "https://h/x", "sha": bad})):
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\x07", text)

    def test_a_sha_that_is_not_a_commit_holds_nothing(self):
        from sampan.plugin_content import floating_source
        self.assertIn("不是 commit", floating_source({"source": "url", "url": "https://h/x", "sha": "main"}))
        self.assertEqual(floating_source({"source": "url", "url": "https://h/x", "sha": sha("p")}), "")

    def test_git_does_not_run_in_the_callers_folder(self):
        import os

        from sampan.upstream import Upstream
        run = FakeRunner(strict=True).on(["git"], cp(0, ""))
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": "/keep"}):
            with Upstream(run) as up:
                up.ls_remote("https://github.com/o/r")
                up._ask(["init", "-q", "--bare", "--template=", str(Path(up._cwd()) / "x")], "https://github.com/o/r")
            for c in run.calls:
                self.assertTrue(str(c["cwd"]).split("sampan-upstream-")[0] != str(c["cwd"]) and c["cwd"] != os.getcwd())
                self.assertEqual(c["env"].get("GIT_CEILING_DIRECTORIES"), "/keep")

    def test_a_null_declaration_list_is_taken_as_none(self):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "settings.json").write_text('{"extraKnownMarketplaces": null}')
        self.assertEqual(self.sync(), 0)
        self.pins(my_plugins=OLD)
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.refs()[0], OLD)

    def test_doctor_warns_about_auto_update_on_a_held_marketplace(self):
        from sampan import pins
        self.pins(my_plugins=OLD)
        self.sync()
        known = self.work / "plugins" / "known_marketplaces.json"
        data = json.loads(known.read_text())
        data[M]["autoUpdate"] = True
        known.write_text(json.dumps(data))
        items = pins.doctor_items(self.cfg, self.cfg.profiles["work"], self.state())
        self.assertTrue([i for i in items if i[0] == "warn" and "自動更新" in i[1]])

    def test_a_branch_pin_on_a_new_source_fails_the_add(self):
        from sampan import pins as pins_mod
        self.pins(my_plugins="main")
        with mock.patch.object(pins_mod, "off_ref", return_value="main 是分支，內容會變，不算鎖住；請改成 tag 或 commit"):
            res = apply_market(self.cfg, self.run_, self.out.append, lambda _p: "", M, [MarketChange("work", True, ())], source=REPO)
        self.assertEqual(list(res.failed), ["work"])
        self.assertIn("❌", self.text())
