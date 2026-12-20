"""A text of Python code that does not change with comments, docstrings, blank lines, layout, wording of a refusal, or the
Python version, but does change with any change of what the code decides. Used by tests/test_tree_rules.py to notice a change of
the tree rules (see sampan/treerules.py). `python -m tests.tree_rules_ast` prints the current hashes (for the baseline).

Every node is written as its class and its fields by name; a list is written with its opening, its length and its closing, so
moving a statement in or out of an `if` changes the text; None and an empty list are written (a field that only some Python
versions have, `type_params`, `kind`, `type_comment`, is left out). A constant is its type and its repr. The text of a refusal
(the message argument of deny/ToolError/Stop/Conflict/TreeError/ConfigError/hard…, the `reason=` keyword, and the text a rule
function returns) is `<msg>`, f-strings included; an f-string anywhere else is an ordinary expression (a comparison with
f"agent:{caller_id}" is a rule). An empty string stays an empty string, because in those functions "" means "passes".
"""
import ast
import hashlib
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "sampan"
SKIP_FIELDS = {"type_params", "kind", "type_comment", "ctx"}
MSG_CALLS = {"deny", "ToolError", "Stop", "Conflict", "TreeError", "_bad", "_runtime_bad", "ConfigError", "hard"}
MSG_RETURNS = {"stamp_problem", "switch_on", "old_process_problem", "recheck_restore"}


def _is_text(node):
    return isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value != "")


def _call_name(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _body_without_docstring(body):
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def ser(node, fn=""):
    if isinstance(node, list):
        return "[" + str(len(node)) + ":" + ",".join(ser(x, fn) for x in node) + "]"
    if not isinstance(node, ast.AST):
        return "None" if node is None else f"{type(node).__name__}:{node!r}"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        parts = []
        for name, value in ast.iter_fields(node):
            if name in SKIP_FIELDS:
                continue
            if name == "body":
                value = _body_without_docstring(value)
            parts.append(f"{name}={ser(value, fn)}")
        return f"{type(node).__name__}(" + ";".join(parts) + ")"
    if isinstance(node, ast.Call) and _call_name(node) in MSG_CALLS:
        args = [("<msg>" if _is_text(a) else ser(a, fn)) for a in node.args]
        kws = [f"{k.arg}={'<msg>' if k.arg == 'reason' and _is_text(k.value) else ser(k.value, fn)}" for k in node.keywords]
        return f"Call({ser(node.func, fn)};args=[{len(args)}:{','.join(args)}];kw=[{len(kws)}:{','.join(kws)}])"
    if isinstance(node, ast.Call):
        kws = [f"{k.arg}={'<msg>' if k.arg == 'reason' and _is_text(k.value) else ser(k.value, fn)}" for k in node.keywords]
        return f"Call({ser(node.func, fn)};args={ser(node.args, fn)};kw=[{len(kws)}:{','.join(kws)}])"
    if isinstance(node, ast.Return) and fn in MSG_RETURNS and node.value is not None:
        v = node.value
        if _is_text(v):
            return "Return(<msg>)"
        if isinstance(v, ast.Tuple):
            return "Return(Tuple(" + ",".join("<msg>" if _is_text(e) else ser(e, fn) for e in v.elts) + "))"
    parts = []
    for name, value in ast.iter_fields(node):
        if name in SKIP_FIELDS:
            continue
        parts.append(f"{name}={ser(value, fn)}")
    return f"{type(node).__name__}(" + ";".join(parts) + ")"


def _named(tree, name):
    """Every def, class or module-level assignment called `name`, anywhere in the module."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            found.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            found.append(node)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            found.append(node)
    return found


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def entry_hash(module, names=None):
    """The hash of a whole module (names None) or of the named defs, classes and assignments in it. Raises LookupError when a
    name is not there (a renamed rule function must be looked at, not silently dropped from the guard)."""
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    if names is None:
        return digest(ser(tree))
    out = []
    for name in names:
        nodes = _named(tree, name)
        if not nodes:
            raise LookupError(f"{module}: {name}")
        out.append(f"{name}=" + "|".join(ser(n) for n in nodes))
    return digest("\n".join(out))


# What decides who may stop or reattach whom. Whole modules where the module is the rules; named functions where it is not.
ENTRIES = {
    "treegate.py": ("treegate.py", None),
    "tree.py": ("tree.py", None),
    "treeop.py": ("treeop.py", ("create", "create_restore", "_claim", "_own_start", "helper_state", "helper_alive", "advance_op",
                                "_count_look", "_clear_looks", "cancel_refusal", "_done", "_fail", "input_is_empty", "run_stop",
                                "_Heartbeat", "_unmark", "recheck_restore", "hand_back", "fail_wake", "run_restore", "is_tree_op",
                                "TREE_OP", "STATE", "HELPER", "GRACE_S", "START_S", "MAX_AGE_S", "RECHECKS", "LOOKS", "LOST",
                                "LOST_UNSURE", "RESTORE_HELPER_S", "WAKE_MAX_AGE_S")),
    "mcp_server.py": ("mcp_server.py", ("_tree_caller", "_tree_gate", "tool_stop_child", "tool_restore_child", "mcp_caller")),
    "ids.py": ("ids.py", ("resolve",)),
    "treecmd.py": ("treecmd.py", ("record_new_session", "parent_verdict", "confirm_verdict", "_guard", "_enable")),
    "send.py": ("send.py", ("lookup_caller", "caller_kind", "_owes_notice", "_restore_work")),
    "__init__.py": ("__init__.py", None),
    "update.py": ("update.py", ("current_version", "clean_release", "base_version", "installed_at")),
    "treeenable.py": ("treeenable.py", ("stamp", "run_checks", "notify_problems")),
    "lights.py": ("lights.py", ("light",)),
    "session_run.py": ("session_run.py", ("in_worktree",)),
    "usage.py": ("usage.py", ("near_limit",)),
    "config.py": ("config.py", ("TreeCfg", "_load_tree", "TREE_KEYS")),
}


def current_hashes():
    return {key: entry_hash(*spec) for key, spec in ENTRIES.items()}


if __name__ == "__main__":
    import json
    print(json.dumps(current_hashes(), indent=4, sort_keys=True))
