"""Read-only questions to the git repo of a marketplace or plugin (0.48): which tags it has, what a commit contains.

URLs of plugins outside their marketplace come from someone else's marketplace.json, so git is kept narrow: https, ssh and
http only, no prompts, no hooks or templates of the user, no checkout, time limits; text from there is cleaned before it is shown."""
import json
import posixpath
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .config import is_commit, parse_pin, redact, usable_source
from .plugin_content import floating_source
from .update import git_env

ONE = 15  # seconds for one git command
TOTAL = 90  # seconds for all of them in one sync
BIGGEST = 5_000_000  # bytes of a JSON file that is read
_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
              "GIT_NAMESPACE", "GIT_COMMON_DIR", "GIT_DISCOVERY_ACROSS_FILESYSTEM")
_CONTROL_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]+")
_DOWN_RE = re.compile(r"could not resolve host|failed to connect|couldn't connect|connection (?:refused|timed out|reset)"
                      r"|operation timed out|network is unreachable|no route to host", re.I)


def clean(text, limit=200):
    """Text from upstream for the screen: no control or direction characters, one line, cut, credentials masked."""
    text = redact(_CONTROL_RE.sub(" ", str(text))).strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def git_url(source):
    """The URL git is given for a marketplace source, or None for one it must not get."""
    if not usable_source(source) or source.startswith("-"):
        return None
    return source if "://" in source or source.split("/", 1)[0].count("@") else f"https://github.com/{source}"


def _host(url):
    return url.split("://", 1)[-1].split("/", 1)[0].split("@")[-1].split(":")[0].lower()


@dataclass(frozen=True)
class Target:
    """What a plugin would be at some place of its marketplace. commit None: not known, `why` says it; certain: it will
    not work there either (not a network problem)."""
    version: str = ""
    commit: str | None = None
    floating: str = ""
    why: str = ""
    certain: bool = False


class Unknown(Exception):
    def __init__(self, why, certain=False):
        super().__init__(why)
        self.why, self.certain = why, certain


class Upstream:
    """One sync's questions; every answer is asked once. A host that does not answer is not asked again. A context
    manager: the commits it looks at are kept in a temporary folder that goes away with it."""

    def __init__(self, run, clock=time.monotonic):
        self.run, self.clock = run, clock
        self.started = None
        self.down = {}  # host -> why
        self.refs = {}  # url -> ({ref name: commit}, problem)
        self.folder = None  # TemporaryDirectory, once needed
        self.repos = {}  # url -> bare repo
        self.had = {}  # (url, commit, path) -> parsed JSON, None, or an Unknown

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        if self.folder is not None:
            try:
                self.folder.cleanup()
            except OSError:  # a git child that timed out may still be writing: the folder is in the temp area anyway
                pass
            self.folder = None
        self.repos.clear()

    def git(self, args, url):
        """(stdout, "") or (None, why). url: the repo it may reach (some local-looking commands fetch, too)."""
        host = _host(url)
        if host in self.down:
            return None, self.down[host]
        self.started = self.clock() if self.started is None else self.started
        left = TOTAL - (self.clock() - self.started)
        if left <= 0:
            return None, f"超過 {TOTAL} 秒的時限"
        env = git_env()
        env.update({"LC_ALL": "C", "GIT_ALLOW_PROTOCOL": "https:ssh", "GIT_LITERAL_PATHSPECS": "1"})
        for k in _REPO_VARS:  # `-C` does not beat these: never aim at the caller's repository
            env.pop(k, None)
        env.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
        try:
            r = self.run(["git", "-c", "core.hooksPath=/dev/null", *args], env=env, cwd=self._cwd(), timeout=min(ONE, left))
        except ValueError:  # not text
            return None, "內容不是文字"
        if r.returncode == 0:
            return r.stdout, ""
        why = clean((r.stderr or r.stdout or "").strip() or f"git 結束碼 {r.returncode}")
        if r.returncode == 124 or _DOWN_RE.search(r.stderr or ""):
            self.down[host] = f"連不上 {clean(host, 60)}"
            why = self.down[host]
        return None, why

    def _cwd(self):
        """Where git runs: an empty folder of ours, never the caller's repository (its .git/config, with credential
        helpers and url rewrites, would apply)."""
        if self.folder is None:
            self.folder = tempfile.TemporaryDirectory(prefix="sampan-upstream-")
        return self.folder.name

    def ls_remote(self, url):
        """({"HEAD" / "refs/tags/x" / "refs/tags/x^{}" / "refs/heads/x": commit}, "") or ({}, why)."""
        if url not in self.refs:
            text, why = self.git(["ls-remote", "--", url], url)
            found = {}
            for line in (text or "").splitlines():
                commit, _, name = line.partition("\t")
                found[name] = commit
            self.refs[url] = found, why
        return self.refs[url]

    def tag(self, source, name):
        """(commit of the tag, "", False) or (None, why, whether that is certain)."""
        url = git_url(source)
        if url is None:
            return None, "這種來源查不了", False
        refs, why = self.ls_remote(url)
        if why:
            return None, f"查不到 tag {name}：{why}", False
        if f"refs/heads/{name}" in refs:
            return None, f"{name} 是分支，內容會變，不算鎖住；請改成 tag 或 commit", True
        commit = refs.get(f"refs/tags/{name}^{{}}") or refs.get(f"refs/tags/{name}")
        return (commit, "", False) if commit else (None, f"沒有 {name} 這個 tag", True)

    def tag_problem(self, source, name):
        return self.tag(source, name)[1]

    def _ask(self, args, url):
        text, why = self.git(args, url)
        if text is None:
            raise Unknown(why, "not our ref" in why)
        return text

    def _repo(self, url):
        if url not in self.repos:
            path = str(Path(self._cwd()) / str(len(self.repos)))
            self._ask(["init", "-q", "--bare", "--template=", path], url)
            for key, value in (("url", url), ("promisor", "true"), ("partialclonefilter", "blob:none")):
                self._ask(["-C", path, "config", f"remote.o.{key}", value], url)
            self.repos[url] = path
        return self.repos[url]

    def commit(self, url, ref):
        """The commit of a ref (None: the default branch, or a commit, tag or branch)."""
        if is_commit(ref):
            return ref.lower()
        if ref is not None and parse_pin(ref)[0] is None:
            raise Unknown(f"ref {clean(ref, 60)} 看不懂")
        refs, why = self.ls_remote(url)
        names = ["HEAD"] if ref is None else [f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}"]
        found = next((refs[n] for n in names if n in refs), None)
        if not is_commit(found):
            raise Unknown(why or f"沒有 {clean(ref or 'HEAD', 60)}", not why)
        return found

    def json_at(self, url, commit, path):
        """The JSON object in a file of a commit; None when there is no such file or it is not one."""
        key = (url, commit, path)
        if key not in self.had:
            try:
                self.had[key] = self._json_at(url, commit, path)
            except Unknown as e:
                self.had[key] = e
        if isinstance(self.had[key], Unknown):
            raise self.had[key]
        return self.had[key]

    def _json_at(self, url, commit, path):
        repo = ["-C", self._repo(url)]
        if (url, commit) not in self.had:
            self._ask([*repo, "fetch", "-q", "--depth", "1", "--no-tags", "--filter=blob:none", "o", commit], url)
            self.had[(url, commit)] = True
        if not self._ask([*repo, "ls-tree", commit, "--", path], url).startswith("100"):  # a file, not a link or folder
            return None
        size = self._ask([*repo, "cat-file", "-s", f"{commit}:{path}"], url).strip()  # this may fetch it
        if not size.isdigit() or int(size) > BIGGEST:
            raise Unknown(f"{clean(path, 80)} 太大")
        try:
            data = json.loads(self._ask([*repo, "cat-file", "blob", f"{commit}:{path}"], url))
        except (ValueError, RecursionError):
            return None
        return data if isinstance(data, dict) else None

    def plugin(self, source, ref, short):
        """The Target of plugin `short` when the marketplace `source` is at ref (None: not pinned)."""
        try:
            url = git_url(source)
            if url is None:
                raise Unknown("這種來源查不了")
            commit = self.commit(url, ref)
            catalog = self.json_at(url, commit, ".claude-plugin/marketplace.json")
            entries = catalog.get("plugins") if catalog else None
            entry = next((e for e in entries if isinstance(e, dict) and e.get("name") == short), None) \
                if isinstance(entries, list) else None
            if entry is None:
                raise Unknown(f"那個版本的目錄裡沒有 {clean(short, 60)}", True)
            return self._entry(url, commit, catalog, entry)
        except Unknown as e:
            return Target(why=e.why, certain=e.certain)

    def _entry(self, url, commit, catalog, entry):
        src, why = entry.get("source"), floating_source(entry.get("source"))
        if isinstance(src, str):
            meta = catalog.get("metadata")
            root = meta.get("pluginRoot") if isinstance(meta, dict) and not src.startswith("./") else None
            folder = _inside(root if isinstance(root, str) else "", src)
        elif isinstance(src, dict) and src.get("source") in ("url", "git", "github", "git-subdir"):
            url = git_url(src.get("url") or src.get("repo"))
            folder = _inside(src.get("path") if isinstance(src.get("path"), str) else "")
            if url is None:
                raise Unknown("外部來源的網址不收")
            commit = self.commit(url, src.get("sha") or src.get("ref"))
        else:
            return Target(floating=why, why="這種來源不支援")
        if folder is None:
            raise Unknown("外掛的路徑跑出 repo")
        try:
            manifest = self.json_at(url, commit, posixpath.join(folder, ".claude-plugin/plugin.json")) or {}
        except Unknown as e:
            return Target(commit=commit, floating=why, why=e.why, certain=e.certain)
        # plugin.json first: a catalog may name an older version than what is installed from the other repo
        version = next((v for v in (manifest.get("version"), entry.get("version")) if isinstance(v, str) and v), commit[:12])
        return Target(clean(version, 40), commit, why)


def _inside(*parts):
    """The parts joined as a path inside a repo ("" for its top), or None when it leaves it."""
    path = posixpath.normpath(posixpath.join(".", *parts))
    return None if path.startswith(("/", "../")) or path == ".." else "" if path == "." else path
