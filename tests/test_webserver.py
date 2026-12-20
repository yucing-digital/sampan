"""sampan web (0.40 W1): the route table, the security matrix against a real server on 127.0.0.1, nothing written,
XSS, the static page, and the golden field lists."""
import http.client
import json
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from sampan import person, webcmd, webserver, webview
from sampan.registry import Row, write_rows
from tests.fakes import FakeRunner
from tests.test_webview import A, build, state_files

GOLDEN = Path(__file__).parent / "golden" / "web_api.json"
STATIC = Path(webserver.STATIC_DIR)
KEY = "X-Sampan-Key"


class Live:
    """A real server on 127.0.0.1 with a fake runner behind it."""

    def __init__(self, owner="alice", alias=None):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg, self.run = build(self.tmp)
        if alias:
            write_rows(self.cfg.registry_path, [Row("mine", "claude", "alice", A, "/c", alias=alias)], "t", self.cfg.history_dir)
        self.said = []
        reader = webview.Reader(self.cfg, self.run, owner=owner, installed_at=lambda: 1.0, started_version="1.0")
        self.server, self.auth = webserver.create(reader, say=self.said.append)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def req(self, method, path, headers=None, body=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = (r.status, dict(r.getheaders()), data)
        c.close()
        return out

    def login(self):
        st, _, data = self.req("POST", "/api/redeem", {"Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json"},
                               json.dumps({"token": self.auth.token}))
        assert st == 200, st
        self.key = json.loads(data)["key"]
        return self.key

    def get(self, path, **kw):
        return self.req("GET", path, {KEY: self.key, **kw.pop("headers", {})}, **kw)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.live = Live()
        self.addCleanup(self.live.close)


GET_API = ["/api/overview", "/api/session/mine", "/api/session/mine/snapshot", "/api/dispatches", "/api/settings", "/api/diagnostics"]


class RouteTableTest(unittest.TestCase):
    def test_every_route_is_described_and_has_a_handler(self):
        for r in webserver.ROUTES:
            self.assertIn(r.kind, (webserver.READ, webserver.WRITE))
            self.assertTrue(callable(getattr(webserver.Pages, r.handler, None)), r.handler)
        handlers = {r.handler for r in webserver.ROUTES}
        public = {n for n in vars(webserver.Pages) if not n.startswith("_") and callable(vars(webserver.Pages)[n])}
        self.assertEqual(public, handlers, "a Pages method without a route, or a route without its handler")

    def test_w1_has_no_write_route(self):
        self.assertFalse([r for r in webserver.ROUTES if r.kind == webserver.WRITE])
        self.assertEqual([r.pattern for r in webserver.ROUTES if r.method != "GET"], [r"/api/redeem"])

    def test_api_routes_need_the_key_and_static_do_not(self):
        for r in webserver.ROUTES:
            self.assertEqual(r.key, r.pattern.startswith("/api/") and r.pattern != "/api/redeem", r.pattern)

    def test_snapshot_checks_the_owner(self):
        snap = [r for r in webserver.ROUTES if r.pattern.endswith("/snapshot")][0]
        self.assertTrue(snap.owner_check)

    def test_web_is_a_persons_command(self):
        self.assertEqual(person.COMMAND_TABLE["web"], person.PERSON)
        import argparse
        self.assertEqual(person.needs_person("web", argparse.Namespace()), "sampan web")


class SecurityTest(Base):
    def test_no_key_wrong_key(self):
        self.assertEqual(self.live.req("GET", "/api/overview")[0], 401)
        self.assertEqual(self.live.req("GET", "/api/overview", {KEY: "nope"})[0], 401)
        self.live.login()
        self.assertEqual(self.live.req("GET", "/api/overview", {KEY: "nope"})[0], 401)
        self.assertEqual(self.live.get("/api/overview")[0], 200)

    def test_token_wrong_then_right_then_second_use_ends_the_service(self):
        L = self.live
        origin = {"Origin": f"http://127.0.0.1:{L.port}"}
        self.assertEqual(L.req("POST", "/api/redeem", origin, json.dumps({"token": "wrong"}))[0], 403)
        key = L.login()
        self.assertEqual(L.get("/api/overview")[0], 200)
        # a second redemption, with any token (here the right one): the service is dead, the key is dropped
        self.assertEqual(L.req("POST", "/api/redeem", origin, json.dumps({"token": L.auth.token}))[0], 410)
        self.assertTrue(L.auth.dead)
        self.assertTrue(any("已經用過" in s or "權杖已經用過" in s for s in L.said))
        self.assertFalse(L.auth.check(key), "the key is gone")
        L.thread.join(timeout=5)
        self.assertFalse(L.thread.is_alive(), "the server stopped")

    def test_host_and_origin(self):
        L = self.live
        L.login()
        self.assertEqual(L.get("/api/overview", host="evil.example:80")[0], 403)
        self.assertEqual(L.get("/api/overview", host="127.0.0.1.evil.example")[0], 403)
        self.assertEqual(L.get("/api/overview", host="localhost:5555")[0], 200)
        self.assertEqual(L.get("/api/overview", host="[::1]:5555")[0], 200)
        self.assertEqual(L.get("/api/overview", headers={"Origin": "null"})[0], 403)
        self.assertEqual(L.get("/api/overview", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(L.get("/api/overview", headers={"Origin": f"http://127.0.0.1:{L.port}"})[0], 200)
        body = json.dumps({"token": L.auth.token})
        self.assertEqual(L.req("POST", "/api/redeem", {"Origin": "null"}, body)[0], 403)
        self.assertEqual(L.req("POST", "/api/redeem", {}, body)[0], 403)  # a POST with no Origin is no browser's
        self.assertFalse(L.auth.dead)

    def test_every_other_method_is_405(self):
        L = self.live
        L.login()
        for path in ("/", "/api/overview", "/api/session/mine", "/api/dispatches", "/api/redeem", "/nope"):
            for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
                st, hdr, _ = L.req(method, path, {KEY: L.key})
                self.assertEqual(st, 405, (method, path))
                self.assertTrue(hdr.get("Allow"), (method, path))
        for path in ("/", "/api/overview", "/api/session/mine/snapshot", "/api/settings"):
            self.assertEqual(L.req("POST", path, {KEY: L.key, "Origin": f"http://127.0.0.1:{L.port}"}, "{}")[0], 405, path)
        self.assertEqual(L.req("GET", "/nope", {KEY: L.key})[0], 404)

    def test_response_headers(self):
        L = self.live
        L.login()
        for path in ("/", "/app.js", "/style.css", "/api/overview", "/nope"):
            st, hdr, _ = L.req("GET", path, {KEY: L.key})
            hdr = {k.lower(): v for k, v in hdr.items()}
            self.assertIn("script-src 'self'", hdr["content-security-policy"], path)
            self.assertIn("frame-ancestors 'none'", hdr["content-security-policy"])
            self.assertEqual(hdr["x-frame-options"], "DENY")
            self.assertEqual(hdr["x-content-type-options"], "nosniff")
            self.assertEqual(hdr["cache-control"], "no-store")
            self.assertEqual(hdr["referrer-policy"], "no-referrer")
            self.assertNotIn("access-control-allow-origin", hdr)
        self.assertTrue(L.get("/api/overview")[1]["Content-Type"].startswith("application/json"))

    def test_bound_to_loopback_only(self):
        self.assertEqual(self.live.server.server_address[0], "127.0.0.1")
        import inspect
        self.assertNotIn("host", inspect.signature(webserver.create).parameters)

    def test_idle_service_drops_the_key(self):
        now = [0.0]
        said = []
        a = webserver.Auth(clock=lambda: now[0], say=said.append)
        key, _ = a.redeem(a.token, "x")
        self.assertTrue(a.check(key))
        now[0] += webserver.IDLE_S + 1
        self.assertFalse(a.check(key))
        self.assertTrue(said)
        self.assertTrue(a.dead, "an idle service ends: the token is not usable again")
        self.assertEqual(a.redeem(a.token, "x"), (None, 410))
        self.assertIn("失效", said[-1])

    def test_no_logs_of_paths(self):
        L = self.live
        L.login()
        L.get("/api/session/secret-name")
        self.assertFalse([s for s in L.said if "secret-name" in s])


class NoWriteTest(Base):
    def test_every_get_route_writes_nothing(self):
        L = self.live
        L.login()
        boom = mock.Mock(side_effect=AssertionError("a page wrote"))
        before = state_files(L.tmp)
        raw = {"ram": 8 << 30, "swap_used": 0, "swap_total": 0, "compressed": 0, "level": 1, "load5": 0.1, "cores": 4,
               "swapouts": 3918, "boot": 1797652601.0}  # a Linux-like reading: the sample is taken (and was kept) everywhere
        with mock.patch("sampan.resources.read_raw", return_value=raw), mock.patch("sampan.dispatch.transaction", boom), mock.patch("sampan.lights.mark_seen", boom), \
                mock.patch("sampan.migrate.ensure", boom), mock.patch("sampan.update.write_cache", boom), \
                mock.patch("sampan.update.mark_upgrade_notice", boom, create=True), \
                mock.patch("sampan.fsutil.atomic_write", boom), mock.patch("sampan.machine._write", boom), \
                mock.patch("sampan.cli._upgrade_notice", boom):
            for path in ["/", "/app.js", "/style.css", *GET_API]:
                st, _, data = L.get(path)
                self.assertIn(st, (200, 403, 404, 409), path)
                self.assertNotIn(b"a page wrote", data, path)
        self.assertEqual(state_files(L.tmp), before)
        self.assertFalse([c for c in L.run.calls if c["args"][:2] == ["tmux", "send-keys"]])


class OwnerTest(Base):
    def test_snapshot_rules(self):
        L = self.live
        L.login()
        st, _, data = L.get("/api/session/mine/snapshot")
        self.assertEqual(st, 200)
        self.assertIn("<script>", json.loads(data)["text"])
        self.assertEqual(L.get("/api/session/theirs/snapshot")[0], 403)
        self.assertEqual(L.get("/api/session/down/snapshot")[0], 409)
        self.assertEqual(L.get("/api/session/zzz/snapshot")[0], 404)
        captured = [c["args"] for c in L.run.calls if "capture-pane" in c["args"]]
        self.assertTrue(captured)
        self.assertFalse([a for a in captured if "%2" in a], "the other owner's pane was never read")

    def test_snapshot_is_never_in_the_other_pages(self):
        L = self.live
        L.login()
        for path in ("/api/overview", "/api/session/mine", "/api/session/theirs"):
            self.assertNotIn(b"line one", L.get(path)[2], path)


class RobustTest(Base):
    def test_a_failing_handler_is_a_500_json(self):
        L = self.live
        L.login()
        with mock.patch.object(webview.Reader, "snapshot", side_effect=RuntimeError("x")):
            st, hdr, data = L.get("/api/session/mine/snapshot")
        self.assertEqual((st, json.loads(data)), (500, {"error": "RuntimeError"}))
        with mock.patch.object(webview.Reader, "dispatch", side_effect=RuntimeError("x")):
            self.assertEqual(L.get("/api/dispatch/abcd")[0], 500)
        with mock.patch.object(webview.Reader, "overview", side_effect=RuntimeError("x")):
            st, _, data = L.get("/api/overview")
            self.assertIn("error", json.loads(data))
        self.assertEqual(L.get("/api/overview")[0], 200)

    def test_the_librarys_own_errors_carry_the_headers(self):
        import socket
        s = socket.create_connection(("127.0.0.1", self.live.port), timeout=5)
        s.sendall(b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        raw = b""
        while chunk := s.recv(4096):
            raw += chunk
        s.close()
        text = raw.decode("latin-1").lower()
        self.assertIn("content-security-policy", text)
        self.assertIn("cache-control: no-store", text)

    def test_long_session_names_and_the_cache_are_bounded(self):
        L = self.live
        L.login()
        self.assertEqual(L.get("/api/session/" + "a" * 300)[0], 404)
        for i in range(webserver.MAX_CACHE * 2):
            L.get(f"/api/session/n{i}")
        self.assertLessEqual(len(L.server.pages.cache), webserver.MAX_CACHE + 1)


class DiagnosticsTest(unittest.TestCase):
    def test_a_machine_with_the_launchd_plist_still_gets_its_diagnostics(self):
        import plistlib

        from sampan import doctor, launchd
        cfg, run = build(Path(tempfile.mkdtemp()))
        path = launchd.plist_path(cfg.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps({"Label": launchd.LABEL, "ProgramArguments": launchd.expected_program(doctor.current_sampan()),
                                         "StartCalendarInterval": launchd.SCHEDULE}))
        r = webview.Reader(cfg, run, owner="alice", installed_at=lambda: 1.0)
        out = r.diagnostics()
        self.assertGreater(len(out["checks"]), 5, out)
        self.assertNotIn("error", out)
        self.assertFalse([c for c in out["checks"] if "沒做" in c["title"] and "launchctl" in c["detail"]])
        self.assertTrue([c for c in out["checks"] if "登入狀態：離線" in c["title"]])
        self.assertFalse([c for c in run.calls if c["args"][:3] == ["claude", "auth", "status"]], "no login refresh from the page")
        if __import__("sys").platform == "darwin":
            self.assertTrue([c for c in run.calls if c["args"][:2] == ["launchctl", "print"]])


class OwnerRulesTest(unittest.TestCase):
    """Fails closed (0.40 review): who is "mine" for each shape of configuration."""

    def reader(self, toml_extra, owner, tree_json=None):
        from tests.helpers import TOML, make_env
        tmp = Path(tempfile.mkdtemp())
        cfg = make_env(tmp, TOML + toml_extra)
        write_rows(cfg.registry_path, [Row("one", "claude", "alice", A, "/c"), Row("two", "claude", "work", "bbbbbbbb-0000-4000-8000-000000000002", "/c")],
                   "t", cfg.history_dir)
        if tree_json is not None:
            cfg.state_dir.mkdir(parents=True, exist_ok=True)
            (cfg.state_dir / "tree.json").write_text(json.dumps(tree_json))
        return cfg, webview.Reader(cfg, __import__("tests.fakes", fromlist=["x"]).FakeRunner(), owner=owner, installed_at=lambda: 1.0)

    def mine(self, r):
        return {s["name"]: s["mine"] for s in r.overview()["sessions"]}

    def test_no_idea_of_owners_everything_is_mine(self):
        cfg, r = self.reader("", "")
        self.assertEqual(webview.owner_setup(cfg)[0], False)
        self.assertEqual(webview.owner_problem(cfg, ""), "")
        self.assertEqual(self.mine(r), {"one": True, "two": True})

    def test_limits_owners_fail_closed(self):
        extra = '\n[limits.owners]\nalice = ["alice"]\n'  # work has no owner
        cfg, r = self.reader(extra, "alice")
        self.assertEqual(self.mine(r), {"one": True, "two": False}, "an empty owner is nobody's, not the viewer's")
        cfg, r = self.reader(extra, "")
        self.assertEqual(self.mine(r), {"one": False, "two": False}, "an empty viewer is no session's owner")

    def test_multi_mode_with_a_tree_owner_and_owners(self):
        extra = '\n[limits.owners]\nalice = ["alice"]\nbob = ["work"]\n[tree]\nmode = "multi"\n'
        cfg, r = self.reader(extra, "bob")
        self.assertEqual(self.mine(r), {"one": False, "two": True})

    def test_single_mode_owner_makes_every_session_that_owners(self):
        extra = '\n[tree]\nmode = "single"\nowner = "carol"\n'
        cfg, r = self.reader(extra, "carol")
        self.assertEqual(webview.owner_setup(cfg), (True, frozenset({"carol"})))
        self.assertEqual(self.mine(r), {"one": True, "two": True})
        cfg, r = self.reader(extra, "")
        self.assertEqual(self.mine(r), {"one": False, "two": False})

    def test_tree_json_owner_counts_and_an_unreadable_tree_json_fails_closed(self):
        cfg, r = self.reader("", "x", tree_json={"version": 1, "sessions": {}})
        cfg2, _ = self.reader("", "x", tree_json="not a tree")
        self.assertEqual(webview.owner_setup(cfg2)[0], True)
        self.assertIn("tree.json 讀不了", webview.owner_problem(cfg2, ""))

    def test_start_is_refused_without_or_with_an_unknown_as(self):
        extra = '\n[limits.owners]\nalice = ["alice"]\n'
        cfg, _ = self.reader(extra, "")
        self.assertIn("--as", webview.owner_problem(cfg, ""))
        self.assertIn("不是已知", webview.owner_problem(cfg, "mallory"))
        self.assertEqual(webview.owner_problem(cfg, "alice"), "")
        lines = []
        self.assertEqual(webcmd.cmd_web(cfg, FakeRunner(), lines.append, owner=None, serve=False), 2)
        self.assertTrue(any("--as" in line for line in lines))
        self.assertEqual(webcmd.cmd_web(cfg, FakeRunner(), lines.append, owner="mallory", serve=False), 2)
        server, auth, url = webcmd.cmd_web(cfg, FakeRunner(), lines.append, owner="alice", serve=False)
        server.server_close()


class XssTest(unittest.TestCase):
    def test_hostile_text_is_data_and_the_page_never_uses_innerhtml(self):
        evil = "<img src=x onerror=alert(1)><script>alert(2)</script>"
        L = Live(alias=evil)
        self.addCleanup(L.close)
        L.login()
        st, hdr, data = L.get("/api/overview")
        self.assertEqual(st, 200)
        self.assertTrue(hdr["Content-Type"].startswith("application/json"))
        self.assertEqual({s["name"]: s for s in json.loads(data)["sessions"]}["mine"]["alias"], evil)
        js = (STATIC / "app.js").read_text()
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setAttribute(\"style\"",
                    "javascript:"):
            self.assertNotIn(bad, js, bad)

    def test_index_has_no_inline_script_or_handler(self):
        html = (STATIC / "index.html").read_text()
        for m in re.finditer(r"<script\b([^>]*)>", html):
            self.assertIn("src=", m.group(1))
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", html))
        self.assertNotIn("style=", html)
        self.assertNotIn("<style", html)
        self.assertNotIn("http://", html.replace("http-equiv", ""))
        self.assertNotIn("https://", html)

    def test_no_external_urls_in_the_page(self):
        for f in ("app.js", "style.css"):
            self.assertNotRegex((STATIC / f).read_text(), r"https?://", f)


def compatible(got, want):
    """Same fields. Both sides are shapes (see shape()). A wildcard stands only for what a platform may not give: null matches a
    scalar's type name or an empty list, and an empty list (nothing to show) matches any list. null against a dict or a
    non-empty list, an empty list against a dict or a scalar, and a dict or list against a scalar are differences."""
    def scalar(v):
        return isinstance(v, str)
    if got == "null" or want == "null":
        other = want if got == "null" else got
        return other == "null" or scalar(other) or other == []
    if got == [] or want == []:
        return isinstance(got, list) and isinstance(want, list)
    if isinstance(got, dict) and isinstance(want, dict):
        return got.keys() == want.keys() and all(compatible(got[k], want[k]) for k in got)
    if isinstance(got, list) and isinstance(want, list):
        return compatible(got[0], want[0])
    return got == want


class CompatibleTest(unittest.TestCase):
    def test_wildcards_stand_only_for_a_missing_reading(self):
        self.assertTrue(compatible("null", "int"))
        self.assertTrue(compatible("str", "null"))
        self.assertTrue(compatible("null", []))
        self.assertTrue(compatible([], [{"a": "int"}]))
        self.assertTrue(compatible([{"a": "int"}], []))
        self.assertTrue(compatible({"a": "null"}, {"a": "str"}))

    def test_null_against_a_dict_or_a_non_empty_list_is_a_difference(self):
        self.assertFalse(compatible("null", {"a": "int"}))
        self.assertFalse(compatible({"a": "int"}, "null"))
        self.assertFalse(compatible("null", [{"a": "int"}]))
        self.assertFalse(compatible([{"a": "int"}], "null"))
        self.assertFalse(compatible({"x": "null"}, {"x": {"a": "int"}}))

    def test_an_empty_list_against_a_dict_or_a_scalar_is_a_difference(self):
        self.assertFalse(compatible([], {"a": "int"}))
        self.assertFalse(compatible("str", []))
        self.assertFalse(compatible([], "int"))

    def test_other_differences_still_fail(self):
        self.assertFalse(compatible({"a": "int"}, {"b": "int"}))
        self.assertFalse(compatible("int", "str"))
        self.assertFalse(compatible([{"a": "int"}], [{"a": "str"}]))
        self.assertFalse(compatible({"a": "int"}, [{"a": "int"}]))


def shape(v):
    if isinstance(v, dict):
        return {k: shape(v[k]) for k in sorted(v)}
    if isinstance(v, list):
        return [shape(v[0])] if v else []
    return type(v).__name__ if v is not None else "null"


class GoldenTest(unittest.TestCase):
    def test_field_lists(self):
        L = Live()
        self.addCleanup(L.close)
        L.login()
        got = {}
        for path in ("/api/overview", "/api/session/mine", "/api/settings", "/api/diagnostics"):
            got[path] = shape(json.loads(L.get(path)[2]))
        # null and empty lists carry no type: fields that can be either way are pinned by name only
        if os.environ.get("SAMPAN_WRITE_GOLDEN"):
            GOLDEN.write_text(json.dumps(got, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
        want = json.loads(GOLDEN.read_text())
        self.assertEqual(got.keys(), want.keys())
        for path in got:
            self.assertTrue(compatible(got[path], want[path]), f"{path}: {json.dumps(got[path], ensure_ascii=False)[:600]}")


class CommandTest(unittest.TestCase):
    def test_cmd_web_prints_one_address_and_binds_loopback(self):
        tmp = Path(tempfile.mkdtemp())
        cfg, run = build(tmp)
        lines = []
        server, auth, url = webcmd.cmd_web(cfg, run, lines.append, owner="alice", serve=False)
        self.addCleanup(server.server_close)
        self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/#t=")
        self.assertEqual(sum(1 for line in lines if "#t=" in line), 1)
        self.assertIn(auth.token, url)
        self.assertEqual(server.server_address[0], "127.0.0.1")

    def test_cli_refuses_without_a_terminal(self):
        from sampan import cli
        cfg, _ = build(Path(tempfile.mkdtemp()))
        lines = []
        with mock.patch("sampan.cli.load_config", return_value=cfg), mock.patch("sampan.cli.out", lines.append), \
                mock.patch("sampan.person.refuse", return_value=False), mock.patch("sys.stdin.isatty", return_value=False, create=True):
            rc = cli.main(["web"])
        self.assertEqual(rc, 2)
        self.assertTrue(any("終端機" in s for s in lines))


if __name__ == "__main__":
    unittest.main()
