"""Agents sampan knows by name but does not run (0.47): Antigravity CLI (`agy`), Gemini CLI and Copilot CLI. Their processes are
recognised for two things only: a command one of them runs is an agent's, never a person's (send.lookup_caller, so person.py
and [mcp] confirm hold), and they count as sessions (limits.count). Pure: looks at a process table, imports nothing.

What counts as one (checked on agy 1.6.1; Gemini and Copilot from how their packages install, not run here):
  * the program itself is called antigravity / agy / gemini / copilot (comm, or the first word of the command line);
  * node or bun runs a script that is called gemini / copilot or lies in the package @google/gemini-cli / @github/copilot.
A node, bun or Electron process is nothing by itself: a person's terminal in VS Code, Cursor and the like has those above it.

The Antigravity desktop app is NOT an agent here, although its program can have the same name: a person types in its built-in
terminal, and nothing in the process tree tells that terminal from the app's own agent, exactly as in VS Code with Copilot or in
Cursor. Calling it an agent would lock the person out of their own terminal. So a command the desktop app's agent runs is taken for a
person's: a known limit of a guard that is against accidents, not a security boundary. The app is told from the CLI by the
bundle it runs from (….app/Contents/MacOS/) and by Chromium's helper processes (--type=…), which the CLI does not have."""
import os
import re

NAMES = {"antigravity": "antigravity", "agy": "antigravity", "gemini": "gemini", "copilot": "copilot"}  # program → agent
SCRIPTS = {"gemini": "gemini", "copilot": "copilot"}  # script run by node / bun → agent
PACKAGE = re.compile(r"(?:^|/)(@google/gemini-cli|@github/copilot)/")
PACKAGES = {"@google/gemini-cli": "gemini", "@github/copilot": "copilot"}
RUNTIMES = frozenset({"node", "nodejs", "bun"})
VALUE_OPTIONS = frozenset({"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions", "--env-file"})
# a path to one of the names in a folder with a space. The line alone does not say where the program ends (`/usr/bin/vim x/agy`), so
# it is used only where something else does: _spaced for a program, "/bin/" or "/.bin/" (npx, node_modules) before the name for a script.
SPACED = re.compile(r"/(?:\S|\s(?![\s/-]))*?/(antigravity|agy|gemini|copilot)(?=\s|$)")
PROGRAM = re.compile(r"^/.*?/antigravity(?=\s|$)")  # the program of a command line that starts with its full path (it may have spaces)
BUNDLE = ".app/Contents/MacOS/"
HELPER = "--type="
HEADLESS = ("-p", "--print", "--prompt")


def _spaced(p):
    """Whether the program's own path has a space in it: macOS gives its first 16 characters as comm, and there is one in them.
    (Linux gives the bare name, which needs no path. A space further on is not seen: such a program stays unknown.)"""
    cut = p.args[:16]
    return cut.startswith("/") and " " in cut.rstrip() and p.comm == os.path.basename(cut.rstrip())


def _parse(p):
    """(agent, the words after the program) of one process by its own command line, or (None, [])."""
    words = p.args.split()
    first = os.path.basename(words[0]) if words else ""
    for name in (p.comm, first):
        if name in NAMES:
            return NAMES[name], words[1:]
    if _spaced(p) and (m := SPACED.match(p.args)):
        return NAMES[m.group(1)], p.args[m.end():].split()
    if p.comm not in RUNTIMES and first not in RUNTIMES:
        return None, []
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in VALUE_OPTIONS else 1
    if i >= len(words):
        return None, []
    if (agent := SCRIPTS.get(os.path.basename(words[i]))) is not None:
        return agent, words[i + 1:]
    script = words[i]
    if not script.endswith((".js", ".mjs", ".cjs")):  # a folder with a space splits the path: look up to the first option
        script = " ".join(words[i:]).split(" -", 1)[0]
        if (m := SPACED.match(script)) and m.group(1) in SCRIPTS and m.group(0).endswith((f"/bin/{m.group(1)}", f"/.bin/{m.group(1)}")):
            return SCRIPTS[m.group(1)], " ".join(words[i:])[m.end():].split()
    if m := PACKAGE.search(script):
        return PACKAGES[m.group(1)], script[m.end():].split()[1:] + words[i + len(script.split()):]
    return None, []


def _desktop(procs, p):
    """Whether p belongs to a desktop app of the same name (see the module text). Only the program's own path and a helper's
    first argument are looked at: a prompt typed on the CLI's command line must not turn it into a desktop app."""
    program = PROGRAM.match(p.args)
    return ((program is not None and BUNDLE in program.group(0)) or _is_helper(p)
            or any(c.ppid == p.pid and _is_helper(c) and _parse(c)[0] == "antigravity" for c in procs.values()))


def _is_helper(p):
    return p.args.split()[1:2] != [] and p.args.split()[1].startswith(HELPER)


def other_agent(procs, p):
    """"antigravity" | "gemini" | "copilot" when process p is that agent, else None."""
    if p.zombie:
        return None
    agent = _parse(p)[0]
    return None if agent is None or (agent == "antigravity" and _desktop(procs, p)) else agent


def _ends_by_itself(p):
    rest = _parse(p)[1]
    return rest[:1] == ["mcp"] or any(w in HEADLESS or w.startswith(tuple(f"{h}=" for h in HEADLESS[1:])) for w in rest)


def sessions(procs):
    """[(Proc, agent)] of the interactive ones, each once: a process below one of the same agent (Gemini starts itself again,
    Copilot's script starts its binary) is the same session. Not the ones that end by themselves (-p, mcp)."""
    found = {p.pid: a for p in procs.values() if (a := other_agent(procs, p)) is not None}
    out = []
    for pid, agent in sorted(found.items()):
        seen, cur = {pid}, procs.get(procs[pid].ppid)
        while cur is not None and cur.pid not in seen and found.get(cur.pid) != agent:
            seen.add(cur.pid)
            cur = procs.get(cur.ppid)
        if (cur is None or cur.pid in seen) and not _ends_by_itself(procs[pid]):
            out.append((procs[pid], agent))
    return out
