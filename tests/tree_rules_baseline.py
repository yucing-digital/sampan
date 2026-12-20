"""The baseline of tests/test_tree_rules.py: what the tree rules decided, and the guarded code, when TREE_RULES was RULES_SEEN.
Regenerate with `python -m tests.test_tree_rules` only together with a TREE_RULES bump (see that file)."""
RULES_SEEN = 1

HASHES = {
    "config.py": "dce7d485282ee781",
    "ids.py": "954becf2869f158e",
    "lights.py": "d1882a4db9b91a64",
    "mcp_server.py": "3ee0f6e77570632c",
    "send.py": "2268a4ef4bd32936",
    "session_run.py": "99acfbe1a160d4f1",
    "tree.py": "25960f9b5b56a2f4",
    "treecmd.py": "dc0a3572fc939361",
    "treegate.py": "b5d52419b8450267",
    "treeop.py": "9c5c2d43178f7fd8",
    "usage.py": "a31cb4cc4b490c60"
}

# A guarded file whose hash moved without the rules changing (a log line, a speed-up): {file: {"hash": the new hash,
# "reason": why it is not a change of the rules}}. The reviewer reads the reason. Emptied at every TREE_RULES bump.
UNCHANGED = {}

GOLDEN = {
    "common: a grandchild": [
        False,
        "hard"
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
    "common: another owner (multi)": [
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
    "op: a second stop of the same session is refused": [
        False,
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
    "stop: idle_min 0 turns the idle rule off": [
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
