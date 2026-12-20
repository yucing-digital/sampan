"""The guard on the tree rules (0.39.3): who may stop or reattach whom must not change without TREE_RULES going up by one.

Two layers. The golden verdicts (below) run the rules on fixed situations and compare ok / kind with tests/tree_rules_baseline.py;
the code hashes (tests/tree_rules_ast.py) catch a change of the small core the situations cannot reach. A change that is not a
change of the rules (a log line, a speed-up) is a hash that moved with no verdict moving: write one line for it in UNCHANGED
there (the reviewer reads it). Detectors (status, screens, cmd_stop's own refusals, usage, limits, ctxcheck, procs) are not
rules: a change there does not need the number, only the functions named in ENTRIES are guarded.

When the rules did change: raise TREE_RULES in sampan/treerules.py, set RULES_SEEN, HASHES and GOLDEN in the baseline to the new
values (`python -m tests.test_tree_rules` prints them) and empty UNCHANGED. Users are then asked to run `sampan tree enable`
once after the upgrade.
"""
import json
import unittest
from datetime import timedelta
from unittest import mock

import sampan
from sampan import tree, treegate, treeop, treerules
from sampan.status import State
from tests import tree_rules_ast
from tests.helpers import status_row
from tests.test_treegate import LONG_AGO, MULTI, NOW, S1, S2, S3, S4, SINGLE, Base, dsp, rows

BUMP = ("改了 tree 規則要把 TREE_RULES 加一（sampan/treerules.py），再把 tests/tree_rules_baseline.py 的 RULES_SEEN、HASHES、GOLDEN 換成"
        "新的（python -m tests.test_tree_rules 會印），UNCHANGED 清空。用戶升版後會被要求重跑一次 sampan tree enable。")


def verdict(v):
    return (v.ok, "" if v.ok else v.kind)


class Golden(Base):
    """One situation per rule: everything else is made to pass, so a flipped verdict is that rule changing."""

    def setUp(self):
        super().setUp()
        self.record = {"by": f"agent:{S1}", "at": NOW.isoformat(), "session_id": "x2", "transcript": {"size": 5, "mtime_ns": 7}}
        for p in (mock.patch.object(treegate, "conversation_stat", lambda cfg, row: (5, 7)),
                  mock.patch("sampan.session_run.in_worktree", lambda agent, cwd: False)):
            p.start()
            self.addCleanup(p.stop)

    def common(self, caller=S1, target=S2, **kw):
        return verdict(treegate.gate_common(self.world(**kw), caller, target))

    def stop(self, w=None, target=S2, caller=S1, **kw):
        w = w or self.world(**kw)
        v = treegate.gate_common(w, caller, target)
        return verdict(v if not v.ok else treegate.gate_stop(w, caller, target))

    def restore(self, tokens=100_000, hot=(), stopped=True, record="ok", **kw):
        st = {S2: status_row("w1", State.STOPPED, id=S2)} if stopped is True else (stopped or {})
        if record is not None:
            tree.edit_runtime(self.cfg.state_dir, lambda rt: rt.target(S2).__setitem__(
                "stopped_by", self.record if record == "ok" else record), now=NOW)
        w = self.world(st=st, **kw)
        if stopped is None:
            w.status.pop(S2, None)
        v = treegate.gate_common(w, S1, S2)
        return verdict(v if not v.ok else treegate.gate_restore(w, S1, S2, tokens_fn=lambda *a: tokens, hot_fn=lambda *a: list(hot)))

    def reconfigure(self, extra):
        self.make(extra)

    def edit(self, fn):
        tree.edit(self.cfg.state_dir, fn)

    def scenarios(self):
        out = {}
        out["stop: a plain idle child"] = self.stop()
        out["stop: just under soft_ctx passes"] = self.stop(st={S2: {"tokens": self.cfg.tree.soft_ctx}})
        out["stop: one over soft_ctx is refused"] = self.stop(st={S2: {"tokens": self.cfg.tree.soft_ctx + 1}})
        edge = NOW - timedelta(minutes=self.cfg.tree.idle_min)
        out["stop: idle exactly idle_min passes"] = self.stop(st={S2: {"last": edge}}, attach={"w1": (0, NOW)}, seen={"w1": NOW})
        self.reconfigure(MULTI)
        out["common: another owner's child is refused (multi)"] = self.common(target=S3)
        self.edit(lambda t: setattr(t.ensure(S2), "parent", S3))  # S2 is the root's owner's but not the root's child
        out["common: a root caller has no extra reach"] = self.common(target=S2)
        self.reconfigure(SINGLE)
        out["common: switch off"] = (lambda: (self.reconfigure(SINGLE.replace("enabled = true", "enabled = false")), self.common())[-1])()
        self.reconfigure(SINGLE)
        self.stamp(owner="bob")
        out["common: stamp bound to another owner"] = self.common()
        self.stamp()
        with mock.patch.object(sampan, "BOOT_VERSION", "0.36.0"):
            out["common: a process older than the install"] = self.common()
        self.edit(lambda t: setattr(t.ensure(S2), "confirmed_at", ""))
        out["common: an unconfirmed parent"] = self.common()
        self.reconfigure(SINGLE)
        self.edit(lambda t: setattr(t.ensure(S3), "parent", S2))
        out["common: a grandchild"] = self.common(target=S3)
        self.reconfigure(SINGLE)
        self.edit(lambda t: (setattr(t.ensure(S4), "parent", S1), setattr(t.ensure(S4), "confirmed_at", NOW.isoformat()),
                             setattr(t.ensure(S4), "set_by", "human")))
        out["common: never_stop"] = self.common(target=S4)
        out["common: caller not registered"] = self.common(caller="9" * 8 + "-0000-4000-8000-000000000009")
        out["common: caller is the target"] = self.common(caller=S1, target=S1)
        out["common: caller retired"] = verdict(treegate.gate_common(
            self.world(rows_=[__import__("dataclasses").replace(r, state="retired") if r.id == S1 else r for r in rows()]), S1, S2))
        out["common: caller is Codex"] = verdict(treegate.gate_common(
            self.world(rows_=[__import__("dataclasses").replace(r, agent="codex") if r.id == S1 else r for r in rows()]), S1, S2))
        out["stop: not running"] = self.stop(st={S2: status_row("w1", State.STOPPED, id=S2)})
        out["stop: busy is transient"] = self.stop(st={S2: {"agent_status": "busy"}})
        out["stop: waiting for a permission"] = self.stop(st={S2: {"agent_status": "waiting"}})
        out["stop: context unreadable"] = self.stop(st={S2: {"tokens": None}})
        out["stop: context over soft_ctx"] = self.stop(st={S2: {"tokens": 300_000}})
        with mock.patch("sampan.session_run.in_worktree", lambda agent, cwd: True):
            out["stop: a worktree session"] = self.stop()
        self.edit(lambda t: None)
        tree.edit_runtime(self.cfg.state_dir, lambda rt: rt.target(S2).__setitem__(
            "stopping", {"pid": 1, "start": "x", "at": NOW.isoformat(), "op": "stop"}), now=NOW)
        out["stop: being stopped is transient"] = self.stop()
        tree.edit_runtime(self.cfg.state_dir, lambda rt: rt.target(S2).pop("stopping", None), now=NOW)
        op = dsp("aaaa", S1, S2, "sent", extra={"tree_op": "stop"})
        out["stop: an op is open is transient"] = self.stop(items=[op])
        out["stop: pending dispatch"] = self.stop(items=[dsp("bbbb", S3, S2, "sent")])
        owed = dsp("cccc", S2, S3, "done", notify=True)
        out["stop: a finished dispatch whose notice is owed"] = self.stop(items=[owed])
        self.edit(lambda t: (setattr(t.ensure(S3), "parent", S2), setattr(t.ensure(S3), "confirmed_at", ""), setattr(t.ensure(S3), "set_by", "new_session:x")))
        out["stop: a running child, even an unconfirmed one"] = self.stop()
        self.reconfigure(SINGLE)
        out["stop: somebody attached"] = self.stop(attach={"w1": (1, NOW)})
        recent = NOW - timedelta(hours=1)
        out["stop: unseen result (待看)"] = self.stop(st={S2: {"last": recent}}, attach={"w1": (0, LONG_AGO)}, seen={"w1": LONG_AGO})
        out["stop: recent activity"] = self.stop(st={S2: {"last": NOW - timedelta(minutes=10)}}, attach={"w1": (0, NOW)}, seen={"w1": NOW})
        out["stop: no last activity"] = self.stop(st={S2: {"last": None}})
        self.reconfigure(SINGLE.replace("y10_checked", "idle_min = 0\ny10_checked"))
        out["stop: idle_min 0 turns the idle rule off"] = self.stop(st={S2: {"last": NOW - timedelta(minutes=1)}}, attach={"w1": (0, NOW)}, seen={"w1": NOW})
        self.reconfigure(SINGLE)
        tree.edit_runtime(self.cfg.state_dir, lambda rt: rt.add_event("target", S2, "restore", NOW - timedelta(minutes=5)), now=NOW)
        out["stop: regrace after a restore"] = self.stop()
        out["stop: a Codex target"] = verdict(treegate.gate_stop(self.world(rows_=[
            __import__("dataclasses").replace(r, agent="codex") if r.id == S2 else r for r in rows()]), S1, S2))
        rate = None
        for _ in range(self.cfg.tree.parent_rate + 1):
            rate = treegate.charge_call(self.cfg, S2, NOW)
        out["rate: the parent's calls run out"] = verdict(rate)
        out["restore: a stopped child it stopped"] = self.restore()
        out["restore: not stopped by this caller"] = self.restore(record={"by": "human"})
        out["restore: no record"] = self.restore(record=None)
        out["restore: the session id changed"] = self.restore(record={**self.record, "session_id": "other"})
        with mock.patch.object(treegate, "conversation_stat", lambda cfg, row: (6, 7)):
            out["restore: the transcript changed"] = self.restore()
        out["restore: already running"] = self.restore(stopped=False)
        out["restore: no status"] = self.restore(stopped=None)
        out["restore: state is not STOPPED"] = self.restore(stopped={S2: status_row("w1", State.NO_AGENT, id=S2)})
        out["restore: quota hot"] = self.restore(hot=["5h"])
        out["restore: context unreadable"] = self.restore(tokens=None)
        out["restore: context over soft_ctx"] = self.restore(tokens=300_000)
        out["restore: a Codex target"] = verdict(treegate.gate_restore(
            self.world(st={S2: status_row("w1", State.STOPPED, id=S2)}, rows_=[
                __import__("dataclasses").replace(r, agent="codex") if r.id == S2 else r for r in rows()]), S1, S2))
        tree.edit_runtime(self.cfg.state_dir, lambda rt: rt.add_event("target", S2, "stop", NOW - timedelta(minutes=5)), now=NOW)
        out["restore: cooldown after a stop"] = self.restore()
        self.edit(lambda t: (setattr(t.ensure(S2), "set_by", "new_session:x"), setattr(t.ensure(S2), "confirmed_at", NOW.isoformat())))
        out["common: a parent set by new_session but confirmed counts"] = self.common()
        self.edit(lambda t: (setattr(t.ensure(S2), "set_by", "human"), setattr(t.ensure(S2), "confirmed_at", NOW.isoformat())))
        calls = [treegate.charge_call(self.cfg, S3, NOW)]
        treegate.refund_call(self.cfg, S3, calls[0].charged, NOW)
        calls += [treegate.charge_call(self.cfg, S3, NOW) for _ in range(self.cfg.tree.parent_rate)]
        out["rate: a refunded call is not counted"] = (all(c.ok for c in calls), "")
        out.update(self.operations())
        self.reconfigure(MULTI)
        for _ in range(self.cfg.tree.root_rate + 1):
            rate = treegate.charge_call(self.cfg, S1, NOW)
        out["rate: the root's calls run out"] = verdict(rate)
        from dataclasses import replace

        from sampan import ids
        twin = [replace(r, tmux="w1") if r.id == S3 else r for r in rows()]
        out["ids: a name two sessions share (what resolve does)"] = (not isinstance(ids.resolve(twin, "w1"), str), "")
        out["ids: an id resolves"] = (not isinstance(ids.resolve(rows(), S2), str), "")
        lead, w1 = rows()[0], rows()[1]
        treeop.create(self.cfg, lead, w1, "stop", NOW)
        try:
            treeop.create(self.cfg, lead, w1, "stop", NOW)
            second = True
        except treeop.Conflict:
            second = False
        out["op: a second stop of the same session is refused"] = (second, "")
        out.update(self.input_box())
        return out

    def operations(self):
        """Through treeop: the wake record, the last check before a launch, and what the helper writes into stopped_by."""
        from sampan import send
        from sampan.registry import write_rows
        from tests.fakes import FakeRunner, cp
        out = {}
        write_rows(self.cfg.registry_path, rows(), "t", self.cfg.history_dir)
        lead, w1 = rows()[0], rows()[1]
        d = treeop.create_restore(self.cfg, lead, w1, NOW)
        try:
            treeop.create_restore(self.cfg, lead, w1, NOW)
            second = True
        except treeop.Conflict:
            second = False
        out["op: a second restore request of the same caller is refused"] = (second, "")
        why = treeop.recheck_restore(self.cfg, FakeRunner(strict=True), d, NOW + timedelta(seconds=treeop.WAKE_MAX_AGE_S + 1),
                                     world_fn=lambda cfg, run, now, items=None: self.world(items=items))
        out["op: a restore request that waited too long"] = ("放太久" in why, "")
        started = []
        stopped = {S2: status_row("w1", State.STOPPED, id=S2)}
        job = ("launch", "w1", S2, [d.id], "", (d.id,))
        with mock.patch.object(treegate, "build_world", lambda cfg, run, now, items=None: self.world(st=stopped, items=items)), \
                mock.patch("sampan.restore.start_one", lambda *a, **k: started.append(1) or ""):
            send._restore_work(self.cfg, FakeRunner(strict=True), job, sleep=lambda s: None, snapshot_fn=None,
                               status_fn=lambda c, r, snapshot_fn=None: [], now=NOW)
        out["op: the last check before a launch stops a reattach that is not allowed"] = (bool(started), "")
        op = treeop.create(self.cfg, lead, w1, "stop", NOW + timedelta(minutes=1))
        with mock.patch.object(treegate, "conversation_stat", lambda cfg, row: (5, 7)):
            ps = FakeRunner().on(["ps", "-o", "lstart="], cp(out="Sun Dec 13 12:00:00 2026\n"))
            treeop.run_stop(self.cfg, ps, op.id, lambda m: None, now_fn=lambda: NOW + timedelta(minutes=1),
                            sleep=lambda s: None, empty_fn=lambda cfg, run, st: True,
                            stop_fn=lambda cfg, run, out_, names, timeout, stopped, left, why, timed, sleep: stopped.extend(names),
                            world_fn=lambda cfg, run, now, items=None: self.world(items=items, now=NOW + timedelta(minutes=1)))
        mark = (tree.load_runtime(self.cfg.state_dir).targets.get(S2) or {}).get("stopped_by") or {}
        out["op: a stop is recorded as done by the caller, not the target"] = (mark.get("by") == f"agent:{S1}", "")
        return out

    def input_box(self):
        from tests.test_steps import ACTIVE, DRAFT

        class Pane:
            session, pane_id = "w1", "%1"

        def box(panes, screen):
            class FakeTmux:
                def __init__(self, run):
                    pass

                def panes(self):
                    return panes

                def capture(self, target, lines=30, escapes=False):
                    return screen
            with mock.patch.object(treeop, "Tmux", FakeTmux):
                st = status_row("w1", State.RUNNING, id=S2)
                return (treeop.input_is_empty(self.cfg, None, st), "")
        return {"input: empty box": box([Pane()], ACTIVE), "input: typed text": box([Pane()], DRAFT), "input: two panes": box([Pane(), Pane()], ACTIVE)}


def compute():
    case = Golden()
    case.setUp()
    try:
        return case.scenarios()
    finally:
        case.doCleanups()
        __import__("shutil").rmtree(case.tmp, ignore_errors=True)


class GuardTest(unittest.TestCase):
    def baseline(self):
        from tests import tree_rules_baseline as b
        return b

    def test_the_number_and_the_baseline_agree(self):
        b = self.baseline()
        self.assertEqual(treerules.TREE_RULES, b.RULES_SEEN,
                         f"TREE_RULES（{treerules.TREE_RULES}）和基準檔的 RULES_SEEN（{b.RULES_SEEN}）不同。{BUMP}")

    def test_no_rule_situation_changed_its_verdict(self):
        b, got = self.baseline(), compute()
        changed = {k: (b.GOLDEN.get(k), v) for k, v in got.items() if tuple(b.GOLDEN.get(k) or ()) != v}
        missing = sorted(set(b.GOLDEN) - set(got))
        self.assertFalse(changed or missing, f"判定變了：{changed}；不見了：{missing}。{BUMP}")

    def test_no_guarded_code_changed_without_a_reason_or_the_number(self):
        b = self.baseline()
        now = tree_rules_ast.current_hashes()
        moved = sorted(k for k, h in now.items() if b.HASHES.get(k) != h)
        no_reason = [k for k in moved if not any(n.get("hash") == now[k] and n.get("reason", "").strip() for n in b.UNCHANGED.get(k, []))]
        self.assertFalse(no_reason,
                         f"這些檔案裡受守護的程式變了：{no_reason}。如果改的是規則：{BUMP} 如果不是規則（記錄、效能…），在基準檔的 "
                         f"UNCHANGED[檔案] 加一筆 {{'hash': 目前的雜湊, 'reason': 為什麼不是規則}}（清單會累積）。改基準檔要經審查，審的人會讀每一筆。")

    def test_every_guarded_name_exists(self):
        tree_rules_ast.current_hashes()  # raises LookupError for a renamed or removed name

    def test_every_unchanged_note_has_a_hash_and_a_reason(self):
        b = self.baseline()
        bad = [(k, n) for k, notes in b.UNCHANGED.items() for n in notes
               if not (n.get("hash") and str(n.get("reason", "")).strip()) or k not in tree_rules_ast.ENTRIES]
        self.assertFalse(bad, f"UNCHANGED 的每一筆要有 hash 和 reason，檔案要在 ENTRIES 裡：{bad}")


class SerializerTest(unittest.TestCase):
    def h(self, code):
        import ast
        return tree_rules_ast.digest(tree_rules_ast.ser(ast.parse(code)))

    def test_comments_docstrings_layout_and_refusal_wording_do_not_count(self):
        a = 'def f(x):\n    """doc"""\n    # c\n    if x:\n        return deny("a")\n    return OK\n'
        b = 'def f(x):\n    if x:\n\n        return deny(f"b {x}")\n    return OK\n'
        self.assertEqual(self.h(a), self.h(b))

    def test_moving_a_return_in_or_out_of_a_condition_counts(self):
        self.assertNotEqual(self.h("def f(x):\n    if x:\n        return deny('a')\n    return OK\n"),
                            self.h("def f(x):\n    if x:\n        pass\n    return deny('a')\n    return OK\n"))
        self.assertNotEqual(self.h("def f(x):\n    return deny('a')\n    return OK\n"), self.h("def f(x):\n    return deny('a')\n"))

    def test_a_changed_comparison_constant_or_name_counts(self):
        base = "def f(s):\n    return s.tokens > soft\n"
        for other in ("def f(s):\n    return s.tokens >= soft\n", "def f(s):\n    return s.tokens > hard\n", "def f(s):\n    return s.tokens > 5\n"):
            self.assertNotEqual(self.h(base), self.h(other))

    def test_a_returned_text_of_a_rule_function_is_not_counted_but_empty_means_passes(self):
        a = 'def stamp_problem(c):\n    if c:\n        return "x"\n    return ""\n'
        b = 'def stamp_problem(c):\n    if c:\n        return "y"\n    return ""\n'
        c = 'def stamp_problem(c):\n    if c:\n        return ""\n    return ""\n'
        self.assertEqual(self.h(a), self.h(b))
        self.assertNotEqual(self.h(a), self.h(c))

    def test_an_fstring_outside_a_message_is_a_rule_and_inside_one_is_not(self):
        a = "def f(r, caller_id, target_id):\n    return r.get('by') != f'agent:{caller_id}'\n"
        b = a.replace("{caller_id}", "{target_id}")
        self.assertNotEqual(self.h(a), self.h(b))
        m1 = "def f(x, who):\n    return deny(f'{who} no')\n"
        m2 = "def f(x, who):\n    return deny(f'{x} other')\n"
        self.assertEqual(self.h(m1), self.h(m2))
        self.assertEqual(self.h("def f():\n    raise TreeError('a')\n"), self.h("def f():\n    raise TreeError('b')\n"))

    def test_other_strings_count(self):
        self.assertNotEqual(self.h("def f(d):\n    return d.get('by') == 'human'\n"), self.h("def f(d):\n    return d.get('by') == 'agent'\n"))


if __name__ == "__main__":
    print("RULES_SEEN =", treerules.TREE_RULES)
    print("HASHES =", json.dumps(tree_rules_ast.current_hashes(), indent=4, sort_keys=True))
    print("GOLDEN =", json.dumps({k: list(v) for k, v in compute().items()}, indent=4, ensure_ascii=False, sort_keys=True))
