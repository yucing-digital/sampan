"""A real `mcp serve` loop (real pipes, real os.execve) for tests/test_mcp_reload.py: run as `python -m tests.reload_child`.
It serves JSON-RPC on stdin/stdout, and after a few moments swaps to "the new version" by exec'ing itself. The second
incarnation takes the handover; env: RELOAD_TMP (a folder), RELOAD_BOOTED (the version this run says it started with)."""
import dataclasses
import os
import sys
import tempfile
from pathlib import Path

from sampan import mcp_reload, mcp_server
from sampan.send import Caller
from tests.fakes import FakeRunner
from tests.helpers import make_env


def main():
    mcp_reload.LOOK_EVERY_S, mcp_reload.SETTLE_S, mcp_reload.JITTER_S = 0.05, 0.1, 1
    mcp_reload.LineReader.poll_s = 0.05
    handover = mcp_reload.take_handover(os.environ, os.getpid())
    tmp = Path(os.environ.get("RELOAD_TMP") or tempfile.mkdtemp())
    cfg = make_env(tmp)
    cfg = dataclasses.replace(cfg, mcp_reload=True)
    caller = Caller("a", "alice", "claude", "%1", id="id-a")
    rl = mcp_reload.Reload(cfg, booted="9.9.9" if handover else os.environ["RELOAD_BOOTED"], version_fn=lambda: "9.9.9", installed_at=lambda: None,
                           run_check=lambda target: None, launcher=["-m", "tests.reload_child"],
                           log=lambda text: print(text, file=sys.stderr, flush=True))
    proto, sys.stdout = sys.stdout, sys.stderr
    return mcp_server.serve(cfg, FakeRunner(strict=True), mcp_reload.LineReader(0), proto, caller=caller, parent_agent=True,
                            start_of=None, watch_interval=None, reload=rl, handover=handover)


if __name__ == "__main__":
    sys.exit(main())
