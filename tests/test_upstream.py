"""What sync --dry-run asks upstream (0.48), against a git that answers from a dict."""
import json
import unittest
from pathlib import Path

from sampan.upstream import ONE, TOTAL, Upstream, _inside, clean, git_url
from tests.claude_plugins import files, market, sha
from tests.fakes import FakeRunner, cp
from tests.test_pin_sync import NEW, OLD, OTHER, REPO, SAME, TOOLS, Base, M

URL, EXT, EXT_URL = f"https://github.com/{REPO}", sha("ext"), "https://h.example/x.git"


class Git:
    """The answers of git for {url: Repo-like (commits, refs)}; refuses what sampan must never run."""

    def __init__(self, run, repos):
        self.run, self.repos, self.urls, self.asked, self.failing = run, repos, {}, [], {}
        run.on(["git"], self)

    def __call__(self, args):
        env, timeout = self.run.calls[-1]["env"], self.run.calls[-1]["timeout"]
        safe = (env.get("GIT_ALLOW_PROTOCOL"), env.get("GIT_TERMINAL_PROMPT"), args[1:3]) \
            == ("https:ssh", "0", ["-c", "core.hooksPath=/dev/null"]) and 0 < timeout <= ONE
        assert safe, f"git without its limits: {args}"
        words = args[3:]
        folder = None
        if words[0] == "-C":
            folder, words = words[1], words[2:]
        verb = words[0]
        if verb == "init":
            assert "--template=" in words
            Path(words[-1]).mkdir()
            return cp()
        if verb == "config":
            if words[1] == "remote.o.url":
                self.urls[folder] = words[2]
            return cp()
        url = words[-1] if verb == "ls-remote" else self.urls[folder]
        self.asked.append((verb, url))
        if url in self.failing:
            return self.failing[url]
        commits, refs = self.repos[url]
        if verb == "ls-remote":
            return cp(0, "".join(f"{c}\t{n}\n" for n, c in refs.items()))
        if verb == "fetch":
            return cp() if words[-1] in commits else cp(128, "", f"fatal: remote error: upload-pack: not our ref {words[-1]}")
        commit, path = (words[1], words[-1]) if verb == "ls-tree" else words[-1].split(":", 1)
        text = commits[commit].get(path)
        if verb == "ls-tree":
            return cp(0, "" if text is None else f"100644 blob x\t{path}\n")
        return cp(0, f"{len(text.encode())}\n" if words[1] == "-s" else text)


class CleanTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(clean("a\x1b[31mb\nc\u202ed https://u:tok@h/x"), "a b c d https://***@h/x")
        self.assertEqual(len(clean("x" * 999)), 200)

    def test_url(self):
        self.assertEqual(git_url("a/b"), "https://github.com/a/b")
        self.assertEqual(git_url("git@h:a/b"), "git@h:a/b")
        for bad in ("ext::sh -c x", "file:///etc", "-x@h:p", "--upload-pack=x", "/tmp/x", "https://u:t@h/x", None, 3):
            self.assertIsNone(git_url(bad), bad)

    def test_inside(self):
        self.assertEqual([_inside("", "./"), _inside("./plugins/x"), _inside("p", "x")], ["", "plugins/x", "p/x"])
        for bad in ("..", "../x", "a/../../x", "/etc"):
            self.assertIsNone(_inside(bad), bad)


class AskTest(unittest.TestCase):
    def setUp(self):
        self.run_ = FakeRunner(strict=True)
        self.repos = {URL: ({OLD: files(M, {"tools": ("1.0.0", "x"), "bare": (None, "x")})},
                            {"HEAD": OLD, "refs/heads/main": OLD, "refs/tags/v1": SAME, "refs/tags/v1^{}": OLD}),
                      EXT_URL: ({EXT: {".claude-plugin/plugin.json": '{"version": "7.1.0"}', "sub/.claude-plugin/plugin.json": '{"version": "8"}'}},
                                {"HEAD": EXT, "refs/heads/dev": EXT})}
        self.git = Git(self.run_, self.repos)
        self.now = 0
        self.up = Upstream(self.run_, clock=lambda: self.now)
        self.addCleanup(self.up.__exit__)

    def ask(self, ref=None, short="tools", source=REPO):
        return self.up.plugin(source, ref, short)

    def external(self, source, version=None):
        self.repos[URL][0][OLD][".claude-plugin/marketplace.json"] = market(M, ("tools", source, *([version] if version else [])))

    def test_versions(self):
        for ref in (None, OLD, "v1", "main"):
            self.assertEqual((self.ask(ref).version, self.ask(ref).commit), ("1.0.0", OLD))
        self.assertEqual(self.ask(short="bare").version, OLD[:12])

    def test_asked_once(self):
        for _ in range(4):
            self.ask()
        self.assertEqual([a[0] for a in self.git.asked].count("fetch"), 1)
        self.assertEqual([a[0] for a in self.git.asked].count("ls-remote"), 1)

    def test_outside(self):
        self.external({"source": "url", "url": EXT_URL, "sha": EXT}, "6.2.0")
        t = self.ask()
        self.assertEqual((t.version, t.commit, t.floating), ("7.1.0", EXT, ""))
        self.setUp()
        self.external({"source": "git-subdir", "url": EXT_URL, "path": "sub", "ref": "dev"})
        t = self.ask()
        self.assertEqual((t.version, t.commit), ("8", EXT))
        self.assertIn("ref dev", t.floating)

    def test_refused_sources(self):
        for src in ({"source": "url", "url": "ext::sh -c id"}, {"source": "url", "url": "file:///etc"}, {"source": "git", "url": "--x"},
                    {"source": "npm", "package": "x"}, {"source": "command", "command": "id"}, "../../etc",
                    {"source": "git-subdir", "url": EXT_URL, "path": "../..", "sha": EXT},
                    {"source": "url", "url": EXT_URL, "ref": "--upload-pack=x"}, 5):
            self.setUp()
            self.external(src)
            t = self.ask()
            self.assertEqual((t.version, bool(t.why), t.certain), ("", True, False), src)
            self.assertEqual({u for _v, u in self.git.asked}, {URL}, src)

    def test_certain_or_not(self):
        self.assertTrue(self.ask(NEW).certain)
        self.assertTrue(self.ask("v9").certain)
        self.assertTrue(self.ask(short="gone").certain)
        self.git.failing[URL] = cp(128, "", "fatal: repository not found")
        self.up = Upstream(self.run_)
        self.assertFalse(self.ask().certain)

    def test_dead_host_is_asked_once(self):
        for bad in (cp(124, "", "timeout"), cp(128, "", "fatal: Could not resolve host: github.com")):
            self.setUp()
            self.git.failing[URL] = bad
            self.ask()
            self.ask(short="bare")
            self.ask(source="other/repo")
            self.assertEqual(len(self.git.asked), 1)

    def test_total_time(self):
        self.ask()
        self.now = TOTAL + 1
        self.assertIn("時限", self.ask(source="other/repo").why)

    def test_big_or_broken_file(self):
        self.repos[URL][0][OLD][".claude-plugin/marketplace.json"] = " " * 5_000_001
        self.assertIn("太大", self.ask().why)
        for text in ("{", "[]", "[" * 100_000):
            self.setUp()
            self.repos[URL][0][OLD][".claude-plugin/marketplace.json"] = text
            self.assertTrue(self.ask().why)

    def test_folder_goes_away(self):
        self.ask()
        folder = Path(self.up.folder.name)
        self.assertTrue(folder.is_dir())
        self.up.__exit__()
        self.assertFalse(folder.exists())


class DryRunTest(Base):
    def setUp(self):
        super().setUp()
        self.refs_ = {"HEAD": NEW, "refs/heads/main": NEW, "refs/tags/v1": OLD}
        self.git = Git(self.run_, {URL: (self.repos[0].commits, self.refs_)})

    def dry(self, **kw):
        def snap():
            return {str(p): p.read_bytes() for p in sorted(self.work.rglob("*")) if p.is_file()}
        before = snap()
        rc = self.sync(dry_run=True, **kw)
        self.assertEqual(snap(), before)
        self.assertEqual({c["args"][0] for c in self.run_.calls} - {"git"}, set())
        return rc

    def line(self, pid=TOOLS):
        return next(x for x in self.out if x.startswith(f"  {pid}："))

    def test_not_pinned(self):
        self.assertEqual(self.dry(), 0)
        self.assertEqual(self.line(), f"  {TOOLS}：未裝 → 2.0.0（{NEW[:7]}）")
        self.repos[0].head = OLD
        self.sync()
        self.assertEqual(self.dry(only=(TOOLS,)), 0)
        self.assertEqual(self.line(), f"  {TOOLS}：1.0.0（{OLD[:7]}） → 2.0.0（{NEW[:7]}）")
        self.assertFalse([x for x in self.out if OTHER in x])
        self.assertIn(f"  [dry-run] claude plugin update {TOOLS} --scope user", self.out)

    def test_pinned(self):
        self.sync()
        self.assertEqual(self.dry(), 0)
        self.assertIn("→ 不變", self.line())
        self.pins(my_plugins=OLD)
        self.assertEqual(self.dry(), 0)
        self.assertIn(f"→ 1.0.0（{OLD[:7]}） 🔒 鎖在 {OLD[:7]}", self.line())
        self.assertTrue([x for x in self.out if x.startswith(f"  [dry-run] 換 ref：{M} 沒鎖 → {OLD[:7]}")])
        self.assertIn("版本號相同", self.line(OTHER))

    def test_unpin(self):
        self.pins(my_plugins=OLD)
        self.sync()
        self.pins()
        self.assertEqual(self.dry(unpin=(M,)), 0)
        self.assertIn("→ 2.0.0", self.line())

    def test_sure_to_fail(self):
        for ref, word in (("v9", "沒有 v9"), ("main", "是分支"), (sha("nowhere"), "not our ref")):
            self.pins(my_plugins=ref)
            self.assertEqual(self.dry(), 1, ref)
            self.assertIn(word, self.text())

    def test_offline(self):
        self.git.failing[URL] = cp(128, "", "Could not resolve host: github.com")
        self.assertEqual(self.dry(), 0)
        self.assertIn("查不到（連不上 github.com）", self.line())
        self.assertIn(f"  [dry-run] claude plugin install {TOOLS} --scope user", self.out)

    def test_floating(self):
        for commit in self.repos[0].commits.values():
            commit[".claude-plugin/marketplace.json"] = json.dumps({"plugins": [
                {"name": "tools", "source": {"source": "url", "url": EXT_URL}}, {"name": "other", "source": "./plugins/other"}]})
        self.git.repos[EXT_URL] = ({EXT: {}}, {"HEAD": EXT})
        self.pins(my_plugins=OLD)
        self.assertEqual(self.dry(), 1)  # listed, not installed, and sync would not install it
        self.assertIn("鎖了也沒用", self.line())
        self.assertFalse([x for x in self.out if "[dry-run]" in x and TOOLS in x])
        self.assertEqual(self.dry(only=(TOOLS,)), 0)
        self.assertIn(f"  [dry-run] claude plugin install {TOOLS} --scope user", self.out)

    def test_official_is_about(self):
        official = "https://github.com/anthropics/claude-plugins-official"
        self.git.repos[official] = (self.repos[1].commits, {"HEAD": OLD})
        self.dry(profile="alice")
        self.assertIn("→ 約 ", self.line("superpowers@claude-plugins-official"))


if __name__ == "__main__":
    unittest.main()


class EnvTest(unittest.TestCase):
    def test_nothing_aims_at_the_callers_repository(self):
        import os
        from unittest import mock
        run = FakeRunner(strict=True).on(["git"], cp(0, ""))
        with mock.patch.dict(os.environ, {"GIT_DIR": "/x", "GIT_WORK_TREE": "/y", "GIT_INDEX_FILE": "/z"}):
            Upstream(run).ls_remote(URL)
        env = run.calls[0]["env"]
        self.assertFalse({"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"} & set(env))
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https:ssh")
