"""Without [pins] and without any ref, sync, status and doctor do and say what 0.47 did (golden written by 0.47.0's code)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from sampan.doctor import _plugins
from sampan.plugins import cmd_sync, status_lines
from tests.claude_plugins import Claude, Repo, files, sha
from tests.fakes import FakeRunner, cp
from tests.helpers import TOML, make_env

GOLDEN = Path(__file__).parent / "golden" / "plugins_no_pins.json"
OLD, NEW = sha("old"), sha("new")
TOOLS, SUPER = "tools@my-plugins", "superpowers@claude-plugins-official"


def repos(head=NEW):
    mine = Repo("my-plugins", "owner/my-plugins", {
        OLD: files("my-plugins", {"tools": ("1.0.0", "old"), "other": ("1.0.0", "o")}),
        NEW: files("my-plugins", {"tools": ("1.1.0", "new"), "other": ("1.0.0", "o")})}, head=head)
    official = Repo("claude-plugins-official", "anthropics/claude-plugins-official", {
        OLD: files("claude-plugins-official", {"superpowers": (None, "old")}),
        NEW: files("claude-plugins-official", {"superpowers": (None, "new")})}, head=head)
    return [mine, official]


def record():
    """{scenario: {"out", "calls", "rc", "doctor", "status", "settings"}}"""
    result = {}

    def scenario(name, prepare=None, **kw):
        tmp = Path(tempfile.mkdtemp())
        cfg = make_env(tmp, TOML)
        run = FakeRunner(strict=True)
        claude = Claude(cfg, run, repos(OLD))
        work = cfg.home / ".claude-profiles" / "work"
        if prepare:
            prepare(cfg, run, claude, work)
        for r in claude.repos.values():
            r.head = NEW
        run.calls.clear()
        out = []
        rc = cmd_sync(cfg, run, out.append, **kw)
        text = json.dumps({
            "rc": rc, "out": out,
            "calls": [[Path(c["env"].get("CLAUDE_CONFIG_DIR", "-")).name, *c["args"]] for c in run.calls],
            "status": status_lines(cfg), "doctor": [[c.level, c.title, c.detail] for c in _plugins(cfg)],
            "settings": [json.loads((d / "settings.json").read_text()) if (d / "settings.json").exists() else None
                         for d in (cfg.home / ".claude", work)]}, ensure_ascii=False)
        result[name] = json.loads(text.replace(str(tmp), "TMP"))

    def synced(cfg, run, claude, work):
        cmd_sync(cfg, run, lambda _l: None)

    def undeclared(cfg, run, claude, work):
        synced(cfg, run, claude, work)
        s = json.loads((work / "settings.json").read_text())
        del s["extraKnownMarketplaces"]
        (work / "settings.json").write_text(json.dumps(s))

    def odd(cfg, run, claude, work):
        synced(cfg, run, claude, work)
        run.on(["claude", "plugin", "update", TOOLS], cp(1, "", "boom"))
        s = json.loads((work / "settings.json").read_text())
        s["extraKnownMarketplaces"] = {"my-plugins": {}, "stray": {"source": {"source": "github", "repo": "x/y"}}}
        s["enabledPlugins"]["a@b"] = True
        (work / "settings.json").write_text(json.dumps(s))
        known = json.loads((work / "plugins/known_marketplaces.json").read_text())
        known["stray"] = {"source": {"source": "github", "repo": "x/y"}}
        known["my-plugins"]["source"]["repo"] = "someone/else"
        (work / "plugins/known_marketplaces.json").write_text(json.dumps(known))

    scenario("fresh")
    scenario("update", synced)
    scenario("one profile", synced, profile="work")
    scenario("undeclared", undeclared)
    scenario("problems and prune", odd, prune=True)
    return result


class GoldenTest(unittest.TestCase):
    maxDiff = None

    def test_same_as_047(self):
        got = record()
        if os.environ.get("SAMPAN_WRITE_GOLDEN"):
            GOLDEN.write_text(json.dumps(got, ensure_ascii=False, indent=1) + "\n")
        self.assertEqual(got, json.loads(GOLDEN.read_text()))
