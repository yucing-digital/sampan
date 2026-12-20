"""What `sampan web` shows: the read-only data layer (0.40, W0/W1).

Every function here reads and returns plain dicts; none writes anything. Three things that look like reads in other
places write, and are therefore not used: `dispatch.transaction` (lock, purge, flush), `lights.mark_seen` (seen.json),
`machine.load_or_create` (machine.toml), `resources.snapshot` (resources.json) and `migrate.ensure`. A command that
could change anything is refused by `ReadOnlyRun` before it is started: the page works through a runner that only knows
read-only tmux commands and none of the commands that start, stop or install.

`dispatch.load` opens a read-write sqlite connection (store.py has no read-only mode). It does not write, but SQLite may
create the -wal and -shm files beside the database; the tests list those two apart.

Nothing here reads `inboxes` (heartbeats): the question "does this session have a sampan mcp serve" is answered from the
process table (`doctor.mcp_serve_states`, `update.stale_sampan_processes`), so the page is the same whether the
heartbeat exists or not.
"""
import subprocess
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from . import ctxguard, ctxstore, dispatch, doctor, folders, limits, procs, resources, tree, wakeswitch
from . import update as update_mod
from .clock import parse_iso
from .lights import light, load_seen, replied_at
from .registry import RegistryError, load_rows
from .status import CONTEXT_LIMIT, CONTEXT_RATIO, State, status_rows
from .tmux import Tmux
from .ui.text import clean_capture

SNAPSHOT_LINES = 40
SNAPSHOT_MAX_CHARS = 8000
TEXT_PREVIEW = 200

# the only tmux sub-commands the page may run: they read
_TMUX_READS = frozenset({"list-sessions", "list-panes", "list-clients", "list-windows", "show-options", "show-environment",
                         "display-message", "capture-pane", "has-session", "show-messages", "list-keys", "list-buffers", "-V"})
# programs that only read, whatever their arguments
_READ_PROGRAMS = frozenset({"ps", "vm_stat", "sw_vers", "uname", "lsof"})


class WriteRefused(Exception):
    """The page tried to start a command that is not on the list of reads."""


def _tmux_segments(argv):
    """The sub-command of every command in a tmux command line. tmux ends a command at an argument that is `;` or ends in
    `;` (and takes `\\;` as a literal semicolon); to be safe every argument ending in `;` here starts a new command, so a
    literal one is at worst refused for nothing. Flags and their values are skipped."""
    out, first, i = [], True, 1
    seg_start = True
    while i < len(argv):
        a = argv[i]
        if seg_start:
            if first and a in ("-L", "-S", "-f"):
                i += 2
                continue
            if a.startswith("-") and a != "-V" and not a.endswith(";"):
                i += 1
                continue
            if a.rstrip("\\;"):  # "" or ";" alone: the next argument is the command
                out.append(a.rstrip(";").rstrip("\\") if a.endswith(";") else a)
                seg_start = False
            first = False
        if a.endswith(";"):
            seg_start = True
        i += 1
    return out


def _is_keychain_lookup(rest):
    """`find-generic-password` with only `-a <value>` and `-s <value>` pairs (what doctor runs): no -w or -g in any form."""
    if rest[:1] != ["find-generic-password"]:
        return False
    flags = rest[1:]
    if len(flags) % 2:
        return False
    return all(flags[i] in ("-a", "-s") and not flags[i + 1].startswith("-") for i in range(0, len(flags), 2))


def is_read(args):
    """Whether this command line is on the list of reads (the list is what doctor, status and the dispatch store actually
    run; anything else, a new command included, is refused until someone adds it here)."""
    argv = [str(a) for a in args]
    if not argv:
        return False
    prog, rest = Path(argv[0]).name, argv[1:]
    if any("#(" in a for a in argv):  # a tmux format string `#(cmd)` runs a shell command
        return False
    if prog == "tmux":
        segs = _tmux_segments(argv)
        return bool(segs) and all(s in _TMUX_READS for s in segs)
    if prog in _READ_PROGRAMS:
        return True
    if prog == "sysctl":
        return all(not a.startswith("-") or a == "-n" for a in rest) and not any("=" in a for a in rest)
    if prog == "tmutil":
        return rest[:1] == ["isexcluded"]
    if prog == "security":
        return _is_keychain_lookup(rest)
    if prog == "claude":
        return rest == ["--version"]
    if prog == "uv":
        return rest in (["tool", "dir"], ["--version"])
    if prog == "git":
        return rest[:2] == ["config", "--list"]
    if prog == "launchctl":
        return rest[:1] == ["print"]
    if prog == "codex":
        return rest == ["app-server", "daemon", "version"]
    if prog == "sampan":
        return rest == ["--version"]
    return False


def read_only_run(run, *, soft=None):
    """`run`, except that a command that is not on the list of reads raises WriteRefused before it is started. soft: a list;
    then the refused command line is appended to it and answered with exit code 126 instead (the diagnostics page counts it as
    not checked, it does not break the page)."""
    def guarded(args, **kw):
        if not is_read(args):
            if soft is not None:
                soft.append(" ".join(str(a) for a in args)[:80])
                return subprocess.CompletedProcess(list(args), 126, "", "refused: the web page only reads")
            raise WriteRefused(" ".join(str(a) for a in args)[:80])
        return run(args, **kw)
    return guarded


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds") if dt else None


def _read_snapshot(cfg, run, now):
    """The resources snapshot as `resources.snapshot` takes it, without keeping the state file fresh (that writes)."""
    lim = cfg.limits
    raw = resources.read_raw(run)
    samples, red_at, state_boot = resources._load_state(cfg.state_dir)
    if raw.get("boot") is not None and state_boot is not None and raw["boot"] != state_boot:
        samples, red_at = [], None
    rate = resources.rate_since([dict(s) for s in samples], now, raw.get("boot"), raw.get("swapouts"))
    return resources.Snapshot(at=now, rate=rate, last_red_at=red_at, **{k: raw.get(k) for k in (
        "ram", "swap_used", "swap_total", "compressed", "level", "load5", "cores", "swapouts", "boot")}), lim


def owner_setup(cfg):
    """(is there any idea of owners, the owner names known): [limits.owners], [tree] owner and the owners in tree.json. A
    tree.json that cannot be read counts as an idea of owners with no names (fail closed)."""
    names = {n for n, _ in cfg.limits.owners}
    if getattr(cfg.tree, "owner", ""):
        names.add(cfg.tree.owner)
    concept = bool(names)
    try:
        for e in tree.load(cfg.state_dir).entries.values():
            if e.owner:
                names.add(e.owner)
                concept = True
    except tree.TreeError:
        concept = True
    return concept, frozenset(names)


def owner_problem(cfg, owner):
    """Why `sampan web --as owner` may not start, or "": with owners configured, --as is required and must be one of them."""
    concept, known = owner_setup(cfg)
    if not concept:
        return ""
    if not owner:
        if not known:
            return "tree.json 讀不了，沒辦法知道有哪些 owner（所以不啟動）：先修好或移走 tree.json，再用 --as <owner> 啟動"
        return "這台機器的設定有 owner（[limits.owners]、[tree] owner 或 tree.json），要用 --as <owner> 說你是誰：" + "、".join(sorted(known))
    if owner not in known:
        return f"--as {owner} 不是已知的 owner（" + ("、".join(sorted(known)) or "沒有") + "）"
    return ""


class Reader:
    """One page load's view of the machine. `owner` is who the person at the browser says they are (`sampan web --as`);
    it is not proof of anything (docs/en/web.md): it only decides which sessions are "mine"."""

    def __init__(self, cfg, run, *, owner="", now_fn=None, installed_at=None, started_version=""):
        self.cfg = cfg
        self.raw_run = run
        self.run = read_only_run(run)
        self.owner = owner
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.installed_at = installed_at or update_mod.installed_at
        self.started_version = started_version

    # ---- the pieces ------------------------------------------------------------------------------------------------

    def _registry(self):
        try:
            return {r.tmux: r for r in load_rows(self.cfg.registry_path, codex_profile=self.cfg.codex.profile)}, ""
        except RegistryError as e:
            return {}, str(e)

    def _dispatches(self):
        try:
            return dispatch.load(self.cfg.state_dir), ""
        except dispatch.DispatchError as e:
            return [], str(e)

    def _mcp_states(self, rows):
        """{session: (state, started)} for the running Claude sessions (plan §5), read from the process table: of the
        `sampan mcp serve` processes under the session's pane the latest start counts. "stale" when that one started before
        the installed package was written, "current" when it did not, "none" when there is no such process, "unknown" when
        the install time, ps or tmux cannot be read, or a start time or a command line cannot. An old `sampan send` or
        screen in the pane is not a `mcp serve` and counts for nothing."""
        names = [r.name for r in rows if r.state == State.RUNNING and r.agent == "claude" and r.id]
        if not names:
            return {}
        at = self.installed_at() if callable(self.installed_at) else self.installed_at
        table, panes = procs.list_procs(self.run), Tmux(self.run).panes()
        if at is None or not table or panes is None:
            return {n: ("unknown", None) for n in names}
        cutoff = datetime.fromtimestamp(int(at))
        servers, unsure = [], []
        for p in table.values():
            if p.zombie:
                continue
            if (update_mod.sampan_command(p.args) or [])[:2] == ["mcp", "serve"]:
                servers.append(p)
            elif update_mod._SERVE.search(p.args):
                unsure.append(p)
        out = {}
        for n in names:
            roots = [pane.pane_pid for pane in panes if pane.session == n]
            mine = [p for p in servers if any(procs.is_descendant(table, p.pid, r) for r in roots)]
            doubt = [p for p in unsure if any(procs.is_descendant(table, p.pid, r) for r in roots)]
            starts = [procs.start_time(p.pid, self.run) for p in mine]
            started = [t for t in starts if t is not None]
            if started and len(started) == len(starts):
                latest = max(started, key=datetime.fromisoformat)
                out[n] = ("stale" if datetime.fromisoformat(latest) < cutoff else "current", latest)
            elif mine or doubt:
                out[n] = ("unknown", None)
            else:
                out[n] = ("none", None)
        return out

    def owner_of(self, view, reg_row, row):
        if view is not None and reg_row is not None and reg_row.id:
            return view.owner(reg_row.id)[0]
        return self.cfg.limits.owner_of(row.profile)

    def is_mine(self, owner, concept):
        """Fails closed: only a configuration with no idea of owners at all makes every session the viewer's own; with one, a
        session is the viewer's when both name the same owner, and an empty name is nobody's."""
        if not concept:
            return True
        return bool(self.owner) and owner == self.owner

    # ---- the pages -------------------------------------------------------------------------------------------------

    def overview(self):
        now = self.now_fn()
        rows = status_rows(self.cfg, self.run)
        reg, reg_problem = self._registry()
        items, d_problem = self._dispatches()
        warnings = [w for w in (getattr(rows, "warning", None), reg_problem, d_problem) if w]
        try:
            where = folders.load(self.cfg.state_dir).sessions
        except folders.FoldersError as e:
            where = {}
            warnings.append(f"讀不到資料夾設定：{e}")
        view = tree.view(self.cfg, reg.values())
        if view is not None and view.error:
            warnings.append(f"讀不到上下級設定：{view.error}")
        ents = ctxstore.entries(self.cfg.state_dir)
        wakes = wakeswitch.entries(self.cfg.state_dir)
        try:
            attach = Tmux(self.run).attach_times() or {}
        except Exception:  # noqa: BLE001  the light is a hint
            attach = {}
        seen, replied = load_seen(self.cfg.state_dir), replied_at(items)
        pending = {}
        for d in items:
            if d.state in ("queued", "sent"):
                pending[d.to_name] = pending.get(d.to_name, 0) + 1
        mcp = self._mcp_states(rows)
        concept, _known = owner_setup(self.cfg)
        sessions = []
        for r in rows:
            rr = reg.get(r.name)
            attached, last_att = attach.get(r.name, (0, None))
            lt = light(r, attached=attached, last_attached=last_att, seen=seen.get(r.name), replied=replied.get(r.name))
            owner = self.owner_of(view, rr, r)
            limit, source = ctxguard.limit_for(self.cfg, ents, rr) if rr is not None else (self.cfg.ctx.limit, "default")
            warn_at = CONTEXT_RATIO * r.context_window if r.context_window else CONTEXT_LIMIT
            parent = view.parent(r.id)[0] if view is not None and r.id else ""
            sessions.append({
                "name": r.name, "id": r.id, "agent": r.agent, "profile": r.profile, "cwd": rr.cwd if rr else "",
                "folder": where.get(r.name, ""), "alias": r.alias, "model": r.model,
                "state": r.state.value, "state_label": r.run_display, "registry": r.registry, "live": r.live,
                "activity": r.agent_status, "last": _iso(r.last), "light": lt,
                "context": {"tokens": r.tokens, "window": r.context_window, "warn": r.tokens is not None and r.tokens >= warn_at,
                            "limit": limit, "limit_from": source},
                "owner": owner, "mine": self.is_mine(owner, concept), "parent": parent,
                "wake": wakeswitch.mark(wakes.get(r.id)) if r.id else "",
                "mcp_state": mcp.get(r.name, ("", None))[0], "mcp_started": mcp.get(r.name, ("", None))[1], "inbox_pending": pending.get(r.name, 0),
            })
        counts = {k: sum(1 for s in sessions if s["light"] == k) for k in ("執行中", "等人", "待看", "閒置")}
        out = {"now": _iso(now), "machine": self._machine(), "sessions": sessions, "counts": counts,
               "viewer": self.owner, "web_version": self.started_version}
        out["limits"] = self._limits(rows, reg, now, warnings)
        if view is not None:
            out["tree"] = {"mode": self.cfg.tree.mode, "root": view.root_name()}
        if warnings:
            out["warning"] = "；".join(warnings)
        return out

    def _machine(self):
        p = self.cfg.path.parent / "machine.toml" if hasattr(self.cfg.path, "parent") else None
        try:
            data = tomllib.loads(Path(p).read_text(encoding="utf-8"))
            return {"id": str(data.get("id", "")), "name": str(data.get("name", ""))}
        except (OSError, ValueError, TypeError):
            return {"id": "", "name": ""}

    def _limits(self, rows, reg, now, warnings):
        try:
            snap, _ = _read_snapshot(self.cfg, self.run, now.timestamp())
            return limits.report(self.cfg, self.run, rows=list(reg.values()), snap=snap, now=now.timestamp()).as_json()
        except Exception as e:  # noqa: BLE001  the count and the memory are extra
            warnings.append(f"讀不到上限與記憶體：{e}")
            return None

    def session(self, ref):
        """The overview row of one session plus its dispatches and tree place; None when there is no such session."""
        ov = self.overview()
        found = next((s for s in ov["sessions"] if s["name"] == ref or (s["id"] and s["id"].startswith(ref) and len(ref) >= 8)), None)
        if found is None:
            return None
        items, _ = self._dispatches()
        mine = [self._dispatch_row(d) for d in items if found["name"] in (d.from_name, d.to_name)]
        return {"session": found, "dispatches": mine[-50:], "snapshot_available": found["mine"] and found["live"] == "running"}

    def snapshot(self, ref):
        """The last screen of a session: only for a session of the viewer's own that is running; ("", reason) otherwise."""
        ov = self.overview()
        s = next((x for x in ov["sessions"] if x["name"] == ref), None)
        if s is None:
            return None, "no-session"
        if not s["mine"]:
            return None, "not-yours"
        rows = status_rows(self.cfg, self.run, activity=False)
        row = next((r for r in rows if r.name == ref), None)
        if row is None or row.live != "running" or not row.pane:
            return None, "not-running"
        text = clean_capture(Tmux(self.run).capture(row.pane, lines=SNAPSHOT_LINES))
        if isinstance(text, list):
            text = "\n".join(text)
        return text[-SNAPSHOT_MAX_CHARS:], ""

    @staticmethod
    def _dispatch_row(d, full=False):
        row = {"id": d.id, "from": d.from_name, "from_kind": d.from_kind, "to": d.to_name, "state": d.state,
               "status": d.status or d.state, "created": d.created, "sent_at": d.sent_at, "done_at": d.done_at,
               "reason": d.reason, "batch": d.batch, "raw": d.raw,
               "web": bool(d.extra.get("web")), "ctx_warn": d.extra.get("ctx_warn"),
               "text": d.text if full else d.text[:TEXT_PREVIEW], "reply": (d.reply or "") if full else (d.reply or "")[:TEXT_PREVIEW]}
        return row

    def dispatches(self, limit=200):
        items, problem = self._dispatches()
        rows = [self._dispatch_row(d) for d in reversed(items[-limit:])]
        return {"dispatches": rows, "warning": problem} if problem else {"dispatches": rows}

    def dispatch(self, did):
        items, _ = self._dispatches()
        d = next((x for x in items if x.id == did), None)
        return None if d is None else self._dispatch_row(d, full=True)

    def settings(self):
        stale = update_mod.stale_sampan_processes(self.run, installed_at=self.installed_at)
        groups = {}
        for p in stale or []:
            groups.setdefault((p["command"], p["where"]), []).append(p["pid"])
        cached = update_mod.read_cache(self.cfg.state_dir, update_mod.repo())
        latest = cached[0] if cached else None
        current = update_mod.current_version()
        profiles = [{"name": n, "agent": getattr(p, "agent", "claude"), "disabled": bool(getattr(p, "disabled", False)),
                     "owner": self.cfg.limits.owner_of(n)} for n, p in self.cfg.all_profiles.items()]
        return {"version": {"installed": current, "latest": latest, "web_started": self.started_version,
                            "web_is_old": bool(self.started_version) and self.started_version != current},
                "profiles": profiles,
                "ctx": {"mode": self.cfg.ctx.mode, "limit": self.cfg.ctx.limit, "roles": dict(self.cfg.ctx.roles)},
                "tree": {"mode": self.cfg.tree.mode, "explicit": self.cfg.tree.explicit},
                "processes": {"installed_known": stale is not None,
                              "stale": [{"command": c, "where": w, "pids": ps} for (c, w), ps in sorted(groups.items())]}}

    def diagnostics(self):
        now = self.now_fn()
        refused = []
        run = read_only_run(self.raw_run, soft=refused)
        checks = doctor.run_checks(self.cfg, run, now=now, uid=_uid(), offline=True)
        if refused:
            checks.append(doctor.Check("info", f"離線讀取時有 {len(refused)} 個檢查沒做（指令不在唯讀清單）", "；".join(sorted(set(refused)))))
        return {"checks": doctor.as_json(checks), "at": _iso(now)}


def _uid():
    import os
    return os.getuid()


def parse_time(text):
    return parse_iso(text)
