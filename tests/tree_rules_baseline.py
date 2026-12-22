"""The baseline of tests/test_tree_rules.py: what the tree rules decided, and the guarded code, when TREE_RULES was RULES_SEEN.
Regenerate with `python -m tests.test_tree_rules` only together with a TREE_RULES bump (see that file)."""
RULES_SEEN = 1

HASHES = {
    "__init__.py": "356c0a47eafb19d8",
    "config.py": "22977baff64ca46e",
    "ids.py": "86c2114ca1ce29fe",
    "lights.py": "d1882a4db9b91a64",
    "mcp_server.py": "0f45b7e7c7d7f101",
    "send.py": "25269531c6bb7851",
    "session_run.py": "99acfbe1a160d4f1",
    "tree.py": "47ecd57fce10c016",
    "treecmd.py": "2ed42a4e034b6b77",
    "treeenable.py": "2d0fc40bae106753",
    "treegate.py": "0fe38e4a08e56d56",
    "treeop.py": "64d9607aab23b2e7",
    "update.py": "581850c11e732c1a",
    "usage.py": "a31cb4cc4b490c60"
}

# A guarded file whose hash moved without the rules changing (a log line, a speed-up): {file: [{"hash": the new hash,
# "reason": why it is not a change of the rules}, ...]}. A file's list grows with each such change; the reviewer reads every
# reason. Emptied at every TREE_RULES bump.
UNCHANGED = {
    "send.py": [{"hash": "989b84b556cb60d4", "reason": "0.47.0: lookup_caller also recognises Antigravity CLI, Gemini CLI and Copilot CLI (other_agents.py) and calls them an unregistered agent, where it said a person at the terminal (or, under a registered Claude, that Claude's session). No session gains anything: an unregistered caller is refused by every tree tool, and the person-only tree commands now refuse these agents too. Who may stop or reattach whom is untouched."}],
    "mcp_server.py": [{"hash": "832f9218e5cc66cf", "reason": "0.47.0: _tree_caller refuses with its own words while ps cannot say whether an agent started the server (parent_agent None); before, one failed ps at startup refused stop_child / restore_child for good; now a later call is let on to the checks after it once ps shows a claude / codex parent, as a server with a good start always was. Those checks are untouched."}],
    "treeenable.py": [{"hash": "15bc194f5fd1462c", "reason": "0.39.4: only the wording of the 'old sampan process still running' failure text changed (it now names /mcp Reconnect and which processes it cannot fix); the check, its condition and the stale list are untouched."},
                      {"hash": "a79f4ffcba816ab8", "reason": "0.45.0: the enable check hands cfg.state_dir to update.stale_sampan_processes, so a process is judged by the version its heartbeat started with; which checks fail the enable and what a stop or reattach is allowed are untouched."}],
    "treegate.py": [{"hash": "ca292521bd42b806", "reason": "0.39.4: only the wording of the OldProcess refusal in old_process_problem changed (it now adds the /mcp Reconnect hint inside the f-string that is the refusal text); the version comparison and every condition are untouched."}],
}

GOLDEN = {
    "common: a grandchild": [
        False,
        "hard"
    ],
    "common: a parent set by new_session but confirmed counts": [
        True,
        ""
    ],
    "common: a process older than the install": [
        False,
        "hard"
    ],
    "common: a root caller has no extra reach": [
        False,
        "hard"
    ],
    "common: an unconfirmed parent": [
        False,
        "hard"
    ],
    "common: another owner's child is refused (multi)": [
        False,
        "hard"
    ],
    "common: caller is Codex": [
        False,
        "hard"
    ],
    "common: caller is the target": [
        False,
        "hard"
    ],
    "common: caller not registered": [
        False,
        "hard"
    ],
    "common: caller retired": [
        False,
        "hard"
    ],
    "common: never_stop": [
        False,
        "hard"
    ],
    "common: stamp bound to another owner": [
        False,
        "hard"
    ],
    "common: switch off": [
        False,
        "hard"
    ],
    "ids: a name two sessions share (what resolve does)": [
        True,
        ""
    ],
    "ids: an id resolves": [
        True,
        ""
    ],
    "input: empty box": [
        True,
        ""
    ],
    "input: two panes": [
        False,
        ""
    ],
    "input: typed text": [
        False,
        ""
    ],
    "op: a restore request that waited too long": [
        True,
        ""
    ],
    "op: a second restore request of the same caller is refused": [
        False,
        ""
    ],
    "op: a second stop of the same session is refused": [
        False,
        ""
    ],
    "op: a stop is recorded as done by the caller, not the target": [
        True,
        ""
    ],
    "op: the last check before a launch stops a reattach that is not allowed": [
        False,
        ""
    ],
    "rate: a refunded call is not counted": [
        True,
        ""
    ],
    "rate: the parent's calls run out": [
        False,
        "hard"
    ],
    "rate: the root's calls run out": [
        False,
        "hard"
    ],
    "restore: a Codex target": [
        False,
        "hard"
    ],
    "restore: a stopped child it stopped": [
        True,
        ""
    ],
    "restore: already running": [
        False,
        "hard"
    ],
    "restore: context over soft_ctx": [
        False,
        "hard"
    ],
    "restore: context unreadable": [
        False,
        "hard"
    ],
    "restore: cooldown after a stop": [
        False,
        "hard"
    ],
    "restore: no record": [
        False,
        "hard"
    ],
    "restore: no status": [
        False,
        "hard"
    ],
    "restore: not stopped by this caller": [
        False,
        "hard"
    ],
    "restore: quota hot": [
        False,
        "hard"
    ],
    "restore: state is not STOPPED": [
        False,
        "hard"
    ],
    "restore: the session id changed": [
        False,
        "hard"
    ],
    "restore: the transcript changed": [
        False,
        "hard"
    ],
    "stop: a Codex target": [
        False,
        "hard"
    ],
    "stop: a finished dispatch whose notice is owed": [
        False,
        "hard"
    ],
    "stop: a plain idle child": [
        True,
        ""
    ],
    "stop: a running child, even an unconfirmed one": [
        False,
        "hard"
    ],
    "stop: a worktree session": [
        False,
        "hard"
    ],
    "stop: an op is open is transient": [
        False,
        "transient"
    ],
    "stop: being stopped is transient": [
        False,
        "transient"
    ],
    "stop: busy is transient": [
        False,
        "transient"
    ],
    "stop: context over soft_ctx": [
        False,
        "hard"
    ],
    "stop: context unreadable": [
        False,
        "hard"
    ],
    "stop: idle exactly idle_min passes": [
        True,
        ""
    ],
    "stop: idle_min 0 turns the idle rule off": [
        True,
        ""
    ],
    "stop: just under soft_ctx passes": [
        True,
        ""
    ],
    "stop: no last activity": [
        False,
        "hard"
    ],
    "stop: not running": [
        False,
        "hard"
    ],
    "stop: one over soft_ctx is refused": [
        False,
        "hard"
    ],
    "stop: pending dispatch": [
        False,
        "hard"
    ],
    "stop: recent activity": [
        False,
        "hard"
    ],
    "stop: regrace after a restore": [
        False,
        "hard"
    ],
    "stop: somebody attached": [
        False,
        "hard"
    ],
    "stop: unseen result (待看)": [
        False,
        "hard"
    ],
    "stop: waiting for a permission": [
        False,
        "hard"
    ]
}
