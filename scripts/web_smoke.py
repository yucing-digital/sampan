#!/usr/bin/env python3
"""Real-browser check of `sampan web`: a private server over fake sessions (temporary config and state), one throw-away
headless Chrome (its own profile directory, its own debugging port on 127.0.0.1) and a screenshot of every page.
Needs Google Chrome and node 22+; without them it says so and exits 0. Not part of the unit suite.
usage: python3 scripts/web_smoke.py [out-dir]      (default: a new directory under the system temp dir)"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

REAL_HOME = os.environ.get("HOME", "")  # the tests package points HOME at a throw-away directory; Chrome needs the real one to reach the network
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    node = shutil.which("node")
    chrome = CHROME if os.path.exists(CHROME) else shutil.which("google-chrome") or shutil.which("chromium")
    if not node or not chrome:
        print("web-smoke: needs node and Chrome (set CHROME=<path>); skipped")
        return 0
    from tests.test_webapp_render import seed
    from tests.test_webserver import Live
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="web-smoke-"))
    failed = 0

    def browse(live, url, mode):
        """One throw-away Chrome on `url` (its own profile directory and debugging port, both closed afterwards), driven by node."""
        profile = tempfile.mkdtemp(prefix="web-smoke-chrome-")
        port = free_port()
        proc = subprocess.Popen([chrome, "--headless=new", f"--user-data-dir={profile}", "--no-first-run", "--disable-extensions",
                                 "--no-default-browser-check", "--window-size=1280,800", f"--remote-debugging-port={port}",
                                 "--remote-debugging-address=127.0.0.1", url],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "HOME": REAL_HOME})
        try:
            return subprocess.run([node, str(ROOT / "scripts" / "web_smoke_cdp.js"), str(port), f"http://127.0.0.1:{live.port}", str(out), "mine", "d1", mode],
                                  timeout=90).returncode
        finally:
            proc.terminate()  # only the process this script started
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(profile, ignore_errors=True)

    def fresh():
        live = Live()
        seed(live.cfg)
        return live, f"http://127.0.0.1:{live.port}/"

    live, base = fresh()  # every page, then the same address a second time (the token is spent: the second use also ends the service)
    try:
        failed |= browse(live, f"{base}#t={live.auth.token}", "main") != 0
        failed |= browse(live, f"{base}#t={live.auth.token}", "used") != 0
    finally:
        live.close()
    live, base = fresh()  # a wrong token on a service nobody has redeemed yet
    try:
        failed |= browse(live, f"{base}#t=not-the-token", "wrong") != 0
    finally:
        live.close()
    print("screenshots:", out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
