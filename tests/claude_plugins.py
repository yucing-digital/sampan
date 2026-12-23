"""A stand-in for `claude plugin …` that changes the profile's files the way Claude Code 2.1.352 was measured to
(docs of the measurements: the 0.48 design). No network, no processes; git (`ls-remote`, `fetch`, …) is not covered here."""
import hashlib
import json
import shutil
from pathlib import Path

from tests.fakes import cp


def sha(word):
    return hashlib.sha1(word.encode()).hexdigest()


class Repo:
    """An upstream marketplace: commits {sha: {path: text}}, the branch main and tags."""

    def __init__(self, name, source, commits, *, head, tags=None):
        self.name, self.source, self.commits, self.head, self.tags = name, source, commits, head, dict(tags or {})

    def resolve(self, ref):
        if ref in (None, "main"):
            return self.head
        return self.tags.get(ref) or (ref if ref in self.commits else None)


def market(name, *plugins):
    """marketplace.json text; plugins: (name, source) or (name, source, version)."""
    return json.dumps({"name": name, "plugins": [
        {"name": p[0], "source": p[1], **({"version": p[2]} if len(p) > 2 else {})} for p in plugins]})


def files(mkt, plugins):
    """{path: text} of a marketplace whose plugins live in it: {plugin: (version or None, body)}."""
    out = {".claude-plugin/marketplace.json": market(mkt, *[(p, f"./plugins/{p}") for p in plugins])}
    for p, (version, body) in plugins.items():
        out[f"plugins/{p}/.claude-plugin/plugin.json"] = json.dumps({"name": p, **({"version": version} if version else {})})
        out[f"plugins/{p}/body.md"] = body
    return out


class Claude:
    """`run` rule for `claude plugin …` (FakeRunner.on(["claude", "plugin"], claude)). fail: {verb words: callable or CompletedProcess}."""

    def __init__(self, cfg, run, repos):
        self.cfg, self.run, self.repos = cfg, run, {r.name: r for r in repos}
        self.hooks = {}  # "marketplace add" / "marketplace update" / "update" / ... -> fn(args, dir) -> CompletedProcess or None
        run.on(["claude", "plugin"], self)

    # files
    def dir(self):
        env = self.run.calls[-1]["env"]
        return Path(env.get("CLAUDE_CONFIG_DIR") or self.cfg.home / ".claude")

    @staticmethod
    def load(path):
        return json.loads(path.read_text()) if path.exists() else {}

    @staticmethod
    def save(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2))

    def known(self, d):
        return self.load(d / "plugins/known_marketplaces.json")

    def clone(self, d, repo, ref):
        commit = repo.resolve(ref)
        root = d / "plugins/marketplaces" / repo.name
        shutil.rmtree(root, ignore_errors=True)
        for path, text in repo.commits[commit].items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text)
        (root / ".git/refs/heads").mkdir(parents=True)
        if ref in (None, "main"):
            (root / ".git/HEAD").write_text("ref: refs/heads/main\n")
            (root / ".git/refs/heads/main").write_text(commit + "\n")
        else:
            (root / ".git/HEAD").write_text(commit + "\n")

    @staticmethod
    def head(d, name):
        root = d / "plugins/marketplaces" / name / ".git"
        text = (root / "HEAD").read_text().strip()
        return (root / text[5:]).read_text().strip() if text.startswith("ref: ") else text

    # commands
    def __call__(self, args):
        d, words = self.dir(), args[2:]
        verb = " ".join(words[:2]) if words[0] == "marketplace" else words[0]
        if verb in self.hooks:
            r = self.hooks[verb](args, d)
            if r is not None:
                return r
        target = words[2] if words[0] == "marketplace" else words[1]
        return getattr(self, "do_" + verb.replace(" ", "_"))(d, target)

    def source(self, text):
        base, _, ref = text.partition("#")
        src = {"source": "git", "url": base} if "://" in base or base.startswith("git@") else {"source": "github", "repo": base}
        return base, {**src, **({"ref": ref} if ref else {})}

    def do_marketplace_add(self, d, text):
        base, src = self.source(text)
        repo = next((r for r in self.repos.values() if r.source == base), None)
        if repo is None:
            return cp(1, "", "repository not found")
        settings = self.load(d / "settings.json")
        declared = (settings.get("extraKnownMarketplaces") or {}).get(repo.name)
        if declared is not None and declared.get("source") != src:
            return cp(1, "", f'Cannot add marketplace "{repo.name}": its source doesn\'t match its extraKnownMarketplaces entry')
        if repo.resolve(src.get("ref")) is None:
            return cp(1, "", "no branch or tag of this repository holds it")
        self.clone(d, repo, src.get("ref"))  # the order measured: clone, known, declaration
        self.save(d / "plugins/known_marketplaces.json", {**self.known(d), repo.name: {"source": src}})
        if declared is None:
            settings["extraKnownMarketplaces"] = {**(settings.get("extraKnownMarketplaces") or {}), repo.name: {"source": src}}
            self.save(d / "settings.json", settings)
        return cp()

    def usable(self, d, name):
        known = self.known(d).get(name)
        declared = (self.load(d / "settings.json").get("extraKnownMarketplaces") or {}).get(name)
        return known if known and (declared is None or declared.get("source") == known["source"]) else None

    def do_marketplace_update(self, d, name):
        known = self.usable(d, name)
        if known is None:
            return cp(1, "", f"Marketplace '{name}' not found")
        self.clone(d, self.repos[name], known["source"].get("ref"))
        return cp()

    def do_marketplace_remove(self, d, name):
        self.save(d / "plugins/known_marketplaces.json", {k: v for k, v in self.known(d).items() if k != name})
        settings = self.load(d / "settings.json")
        (settings.get("extraKnownMarketplaces") or {}).pop(name, None)
        self.save(d / "settings.json", settings)
        return cp()

    def entry(self, d, pid):
        """(version, commit, source dir or None) of the plugin in the clone."""
        short, name = pid.split("@")
        if self.usable(d, name) is None:
            return None
        root = d / "plugins/marketplaces" / name
        e = next((x for x in json.loads((root / ".claude-plugin/marketplace.json").read_text())["plugins"] if x["name"] == short), None)
        if e is None:
            return None
        if isinstance(e["source"], dict):
            commit = e["source"].get("sha") or sha("external-latest")
            return e.get("version") or commit[:12], commit, None
        src = root / e["source"]
        commit = self.head(d, name)
        return json.loads((src / ".claude-plugin/plugin.json").read_text()).get("version") or commit[:12], commit, src

    def put(self, d, pid, version, commit, src):
        short, name = pid.split("@")
        path = d / "plugins/cache" / name / short / version
        if not path.exists():  # an old directory of the same version is used again as it is
            if src is None:
                path.mkdir(parents=True)
            else:
                shutil.copytree(src, path, symlinks=True)
        ip = self.load(d / "plugins/installed_plugins.json") or {"version": 2, "plugins": {}}
        ip["plugins"][pid] = [{"scope": "user", "version": version, "gitCommitSha": commit, "installPath": str(path)}]
        self.save(d / "plugins/installed_plugins.json", ip)

    def do_install(self, d, pid):
        ip = self.load(d / "plugins/installed_plugins.json").get("plugins", {})
        if pid in ip:
            return cp(0, "already installed")
        e = self.entry(d, pid)
        if e is None:
            return cp(1, "", f'Plugin "{pid}" not found')
        self.put(d, pid, *e)
        settings = self.load(d / "settings.json")
        settings.setdefault("enabledPlugins", {})[pid] = True
        self.save(d / "settings.json", settings)
        return cp()

    def do_update(self, d, pid):
        ip = self.load(d / "plugins/installed_plugins.json").get("plugins", {})
        e = self.entry(d, pid)
        if e is None or pid not in ip:
            return cp(1, "", f'Plugin "{pid}" not found')
        if ip[pid][0]["version"] != e[0]:  # the same version string: "already at the latest version"
            self.put(d, pid, *e)
        return cp()
