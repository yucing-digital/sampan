"""[pins] (0.48): the config, where a marketplace should be, and what status and doctor say about it."""
import json
import tempfile
import unittest
from pathlib import Path

from sampan.config import parse_pin
from sampan.doctor import _plugins
from sampan.pins import Decision, behind, decide
from sampan.plugins import read_state, status_lines
from tests.claude_plugins import sha
from tests.helpers import TOML, make_env

A, B = sha("a"), sha("b")
REPO = "owner/my-plugins"


def config(pins="", toml=TOML):
    return make_env(Path(tempfile.mkdtemp()), toml + pins)


def pin(ref, name="my-plugins"):
    return f'\n[pins]\n{name} = "{ref}"\n'


def src(ref=None, repo=REPO, **more):
    base = {"source": "git", "url": repo} if "://" in repo else {"source": "github", "repo": repo}
    return {**base, **({"ref": ref} if ref else {}), **more}


def put(cfg, profile, known=None, declared=None, name="my-plugins"):
    d = Path(cfg.profiles[profile].config_dir)
    (d / "plugins").mkdir(parents=True, exist_ok=True)
    (d / "plugins/known_marketplaces.json").write_text(json.dumps({name: {"source": known}} if known else {}))
    (d / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {name: {"source": declared}}} if declared else {}))
    return read_state(cfg.profiles[profile])


def head(cfg, profile, text, name="my-plugins"):
    git = Path(cfg.profiles[profile].config_dir) / "plugins/marketplaces" / name / ".git"
    git.mkdir(parents=True, exist_ok=True)
    (git / "HEAD").write_text(text + "\n")


class ParseTest(unittest.TestCase):
    def test_good(self):
        for value, ref in ((A, A), (A.upper(), A), ("v7.0.2", "v7.0.2"), ("release/1.0+x", "release/1.0+x"), ("20261018", "20261018")):
            self.assertEqual(parse_pin(value), (ref, ""))

    def test_bad(self):
        for value in (A[:7], A[:39], "", 5, None, ["v1"], "-v1", "a b", "a..b", "v1/", "v1.lock", "v1\n", "a//b", "v1#x", "a:b"):
            ref, why = parse_pin(value)
            self.assertIsNone(ref, value)
            self.assertTrue(why)


class ConfigTest(unittest.TestCase):
    def test_absent(self):
        cfg = config()
        self.assertEqual((cfg.pins, cfg.pin_problems, cfg.pins_error, cfg.pin_problem("my-plugins")), ({}, {}, "", ""))

    def test_a_wrong_value_is_a_problem_of_that_marketplace_only(self):
        cfg = config(pin("abc1234"))
        self.assertEqual(cfg.pins, {})
        self.assertIn("40 字", cfg.pin_problem("my-plugins"))
        self.assertEqual(cfg.pin_problem("claude-plugins-official"), "")
        self.assertEqual([c.level for c in _plugins(cfg) if "[pins]" in c.title], ["fail"])

    def test_not_a_table_is_a_problem_of_all(self):
        cfg = config(toml="pins = 3\n" + TOML)
        self.assertTrue(cfg.pin_problem("my-plugins") and cfg.pin_problem("claude-plugins-official"))
        self.assertTrue([c for c in _plugins(cfg) if c.level == "fail" and "[pins]" in c.title])
        self.assertTrue([line for line in status_lines(cfg) if "[pins]" in line])

    def test_unknown_marketplace_warns(self):
        found = [c for c in _plugins(config(pin(A, "gone"))) if "gone" in c.title]
        self.assertEqual([c.level for c in found], ["warn"])

    def test_official_marketplace_takes_no_commit(self):
        official = "claude-plugins-official"
        self.assertTrue([c for c in _plugins(config(pin(A, official))) if "官方" in c.title])
        self.assertFalse([c for c in _plugins(config(pin("v1", official))) if "官方" in c.title])


class DecideTest(unittest.TestCase):
    def decide(self, pins="", known=None, declared=None, **kw):
        cfg = config(pins)
        return decide(cfg, put(cfg, "work", known, declared), "my-plugins", **kw)

    def test_pinned(self):
        move = Decision(A, True, source=REPO)
        for known, declared, want in (
                (None, None, move), (None, src(), move), (None, src(A), move), (src(), src(), move), (src(), None, move),
                (src(B), src(B), move), (src(A), src(), move), (src(), src(A), move), (src(A), src(B), move),
                (src(A), src(A), Decision(A)), (src(A), None, Decision(A, declare=True, source=REPO))):
            self.assertEqual(self.decide(pin(A), known, declared), want, (known, declared))

    def test_not_in_pins(self):
        for known, declared in ((None, None), (None, src()), (src(), src()), (src(), None)):
            self.assertEqual(self.decide("", known, declared), Decision(), (known, declared))
        self.assertEqual(self.decide("", src(A), src(A)), Decision(A, kept=True))
        self.assertEqual(self.decide("", src(A), None), Decision(A, declare=True, source=REPO, kept=True))
        self.assertEqual(self.decide("", None, src(A)), Decision(A, True, source=REPO, kept=True))
        for known, declared in ((src(), src(A)), (src(A), src()), (src(A), src(B))):
            self.assertIn("不一致", self.decide("", known, declared).error)

    def test_unpin(self):
        for known, declared in ((src(A), src(A)), (src(A), None), (None, src(A)), (src(), src(A)), (src(A), src())):
            self.assertEqual(self.decide("", known, declared, unpin=True), Decision(None, True, source=REPO))
        self.assertEqual(self.decide("", src(), src(), unpin=True), Decision())

    def test_a_wrong_pin_stops_it(self):
        self.assertTrue(self.decide(pin("abc1234"), src(), src()).error)

    def test_source_spelling_follows_claude(self):
        url = "https://github.com/owner/my-plugins.git"
        self.assertEqual(self.decide(pin(A), src(repo=url), src(repo=url)).source, url)
        self.assertEqual(self.decide(pin(A), None, src(repo=url)).source, url)

    def test_what_cannot_be_added_again(self):
        self.assertIn("sparsePaths", self.decide(pin(A), src(sparsePaths=["x"]), None).error)
        self.assertIn("someone/else", self.decide(pin(A), src(), src(repo="someone/else")).error)
        secret = self.decide(pin(A), src(repo="https://bot:secret@github.com/owner/my-plugins"), None).error
        self.assertTrue(secret)
        self.assertNotIn("secret", secret)
        self.assertEqual(self.decide(pin(A), src(A, sparsePaths=["x"]), src(A, sparsePaths=["x"])), Decision(A))


class ReportTest(unittest.TestCase):
    def report(self, pins, known, declared, text=None):
        cfg = config(pins)
        put(cfg, "work", known, declared)
        if text:
            head(cfg, "work", text)
        found = [c for c in _plugins(cfg) if c.title.startswith("work：marketplace my-plugins")]
        return found, "\n".join(status_lines(cfg))

    def test_held_as_asked(self):
        found, status = self.report(pin(A), src(A), src(A), A)
        self.assertEqual(found, [])
        self.assertIn(f"my-plugins  [pins] {A[:7]}  alice —  work ✔", status)

    def test_each_problem(self):
        for pins, known, declared, text, level, word in (
                (pin(A), src(), src(), None, "fail", "應鎖在"),
                (pin(A), src(A), src(), None, "fail", "載不了"),
                ("", src(A), src(B), None, "fail", "載不了"),
                (pin(A), src(A), src(A), B, "fail", "來源目錄"),
                (pin("main"), src("main"), src("main"), "ref: refs/heads/main", "fail", "是分支"),
                ("", src(A), src(A), A, "warn", "[pins] 沒寫")):
            found, status = self.report(pins, known, declared, text)
            self.assertEqual([c.level for c in found], [level], (word, found))
            self.assertIn(word, found[0].title)
            self.assertIn("來源鎖定：", status)

    def test_wrong_source_says_both_files(self):
        found, _status = self.report(pin(A), src(A, repo="x/y"), src(A, repo="x/y"))
        self.assertEqual(len(found), 1)
        self.assertIn("extraKnownMarketplaces", found[0].detail)

    def test_behind(self):
        for pins, known, declared, ok in ((pin(A), src(A), src(A), True), (pin(A), src(A), None, True), (pin(A), src(), src(), False),
                                          (pin(A), src(A), src(), False), ("", src(), src(), True), ("", src(A), src(A), True),
                                          (pin("abc1234"), src(), src(), False), (pin(A), None, None, True)):
            cfg = config(pins)
            self.assertEqual(not behind(cfg, put(cfg, "work", known, declared), "my-plugins"), ok, (pins, known, declared))


if __name__ == "__main__":
    unittest.main()
