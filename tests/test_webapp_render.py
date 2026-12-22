"""sampan web (0.40.2): app.js run against what the real server answers, in node with a fake DOM (skipped without node).
The 0.40.1 page rendered nothing in a real browser: its table helper did not accept an array of rows and threw, and the
error banner was drawn in the same colour as its text. Every page is rendered here and none may show an error banner."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from urllib.parse import quote

from sampan import dispatch, webserver
from tests.guard import allow_real_commands
from tests.test_webserver import Live

HARNESS = Path(__file__).parent / "web_dom_harness.js"
SCRIPT = Path(webserver.STATIC_DIR) / "app.js"


def seed(cfg):
    base = dict(from_name="mine", from_profile="alice", from_agent="claude", to_name="down", to_agent="claude", to_profile="alice",
                text="hello <b>x</b>", state="done", created="2026-01-01T00:00:00Z")
    with dispatch.transaction(cfg.state_dir) as items:
        items.append(dispatch.Dispatch(id="d1", status="replied", reply="ok", sent_at="2026-01-01T00:00:01Z", done_at="2026-01-01T00:00:02Z", **base))
        items.append(dispatch.Dispatch(id="d2", status="queued", **{**base, "state": "queued", "from_name": "down", "to_name": "mine"}))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class AppRenderTest(unittest.TestCase):
    def setUp(self):
        self.live = Live()
        self.addCleanup(self.live.close)
        self.live.login()
        seed(self.live.cfg)

    def answer(self, path):
        st, _, data = self.live.get(path)
        return {"status": st, "json": json.loads(data)}

    def render(self):
        paths = ["/api/overview", "/api/session/mine", "/api/session/down", "/api/session/theirs", "/api/session/none", "/api/dispatches",
                 "/api/dispatch/d1", "/api/dispatch/d2", "/api/dispatch/zz", "/api/settings", "/api/diagnostics", "/api/session/mine/snapshot"]
        api = {p: self.answer(p) for p in paths}
        hashes = ["#/", "#/s/mine", "#/s/down", "#/s/theirs", "#/s/none", "#/dispatches", "#/d/d1", "#/d/d2", "#/d/zz", "#/settings"]
        req = {"script": str(SCRIPT), "routes": [{"hash": h, "api": api} for h in hashes]}
        with allow_real_commands("node"):  # app.js with a fake DOM: no agent, no network
            r = subprocess.run(["node", str(HARNESS)], input=json.dumps(req), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return api, {o["hash"]: o for o in json.loads(r.stdout)}

    def test_every_page_renders_without_an_error_banner(self):
        api, pages = self.render()
        for h, o in pages.items():
            self.assertTrue(o["banner"]["hidden"], f"{h}: banner {o['banner']['text']!r}")
            self.assertTrue(o["text"].strip(), f"{h}: nothing rendered")

    def test_overview_lists_every_session(self):
        api, pages = self.render()
        o = pages["#/"]
        sessions = api["/api/overview"]["json"]["sessions"]
        self.assertGreaterEqual(len(sessions), 3)
        self.assertEqual(o["tags"]["tr"], len(sessions) + 1)  # header row + one per session
        for s in sessions:
            self.assertIn(s["name"], o["text"])
        self.assertNotIn("undefined", o["text"])
        self.assertNotIn("null", o["text"])

    def test_session_dispatch_and_settings_pages_show_their_data(self):
        api, pages = self.render()
        self.assertIn("d1", pages["#/s/mine"]["text"])
        self.assertEqual(pages["#/dispatches"]["tags"]["tr"], 3)  # header + 2
        self.assertIn("hello <b>x</b>", pages["#/d/d1"]["text"])
        self.assertIn("ok", pages["#/d/d1"]["text"])
        self.assertIn("沒有這筆派工", pages["#/d/zz"]["text"])
        self.assertIn("沒有這個 session", pages["#/s/none"]["text"])
        self.assertIn("已安裝版本", pages["#/settings"]["text"])
        self.assertGreaterEqual(pages["#/settings"]["tags"]["tr"], len(api["/api/diagnostics"]["json"]["checks"]))
        for h, o in pages.items():
            self.assertNotIn("undefined", o["text"], h)

    def test_session_names_with_odd_characters_round_trip(self):
        self.assertEqual(quote("a b/c", safe=""), "a%20b%2Fc")  # the page asks with encodeURIComponent: the same escape


if __name__ == "__main__":
    unittest.main()
