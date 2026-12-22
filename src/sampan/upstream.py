"""Read-only questions to the git repo of a marketplace or plugin (0.48): which tags it has, what a commit contains.

URLs of plugins outside their marketplace come from someone else's marketplace.json, so git is kept narrow: https, ssh and
http only, no prompts, no hooks or templates of the user, no checkout, time limits; text from there is cleaned before it is shown."""
import re
import time

from .config import redact, usable_source
from .update import git_env

ONE = 15  # seconds for one git command
TOTAL = 90  # seconds for all of them in one sync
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


class Upstream:
    """One sync's questions; every answer is asked once. A host that does not answer is not asked again."""

    def __init__(self, run, clock=time.monotonic):
        self.run, self.clock = run, clock
        self.started = None
        self.down = {}  # host -> why
        self.refs = {}  # url -> ({ref name: commit}, problem)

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
        env.update({"LC_ALL": "C", "GIT_ALLOW_PROTOCOL": "https:ssh:http", "GIT_LITERAL_PATHSPECS": "1"})
        env.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
        try:
            r = self.run(["git", "-c", "core.hooksPath=/dev/null", *args], env=env, timeout=min(ONE, left))
        except ValueError:  # not text
            return None, "內容不是文字"
        if r.returncode == 0:
            return r.stdout, ""
        why = clean((r.stderr or r.stdout or "").strip() or f"git 結束碼 {r.returncode}")
        if r.returncode == 124 or _DOWN_RE.search(r.stderr or ""):
            self.down[host] = f"連不上 {clean(host, 60)}"
            why = self.down[host]
        return None, why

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
