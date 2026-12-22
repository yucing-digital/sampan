"""Heartbeats: each `sampan mcp serve` says which session and conversation it serves, so a sender can tell whether
the target can take its inbox through MCP (the `inboxes` table in dispatches.db). Writers hold dispatches.lock."""
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import procs, store
from .clock import parse_iso

HEARTBEAT_S = 120  # 0.41: only the writer's cleanup of other instances' rows uses it; a reader no longer asks how old a beat is
MIN_VERSION = (0, 17)
# what a server that knows the channel rules adds to the version it records. A mark, not a version number: a build from
# between two tags calls itself by the older one.
CHANNEL_MARK = ";channel"
# the same for the local channel rules (another session on this machine): the server records `<version>;channel;local`
LOCAL_MARK = ";local"
# 0.39.4: the version in front is the one this process STARTED with (update.boot_version), not what is installed now. A
# heartbeat of 0.39.3 or older has no such mark: it names the version read from the disk at every beat, so after an upgrade
# an old process that still runs old code names the new version. Without the mark a version is not known: never use it to
# judge whether a process is old (use the process's start time against the install for that), and compare only the part
# before the first ";" (the marks come after it).
BOOT_MARK = ";boot"


def started_version(v):
    """The version a heartbeat's process started with: the part before the first ";" when the string carries BOOT_MARK, else
    None (not known: an older sampan, or a string no sampan wrote)."""
    parts = (v or "").split(";")
    if BOOT_MARK.lstrip(";") not in parts[1:] or parts[0] in ("", "unknown"):
        return None  # "unknown" is no version: a process that did not know its own version says nothing
    return parts[0]


def boot_versions(state_dir):
    """{(pid, process start time): the version that process STARTED with}, from the heartbeats in state_dir (only those
    with BOOT_MARK). Read only, and {} when the database is not there or cannot be read."""
    if state_dir is None:
        return {}
    path = Path(state_dir) / store.DB_FILE
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=5.0)
        try:
            rows = conn.execute("SELECT pid, started, version FROM inboxes").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {(pid, started): v for pid, started, raw in rows if started and isinstance(raw, str) and (v := started_version(raw))}


def version_string(started, installed):
    """What a server records as its version: `<version>;boot;channel;local` when it knows the version it started with
    (`started`), else the installed one without BOOT_MARK (a mark must not claim what is not known)."""
    return (f"{started}{BOOT_MARK}" if started else str(installed)) + CHANNEL_MARK + LOCAL_MARK


def _iso(now):
    return now.isoformat(timespec="seconds")


def _fresh(row, now, window):
    try:
        age = (now - parse_iso(row["at"])).total_seconds()
    except (TypeError, ValueError):
        return False
    return 0 <= age <= window


def _live(row, now, alive, start_of, window=None):
    """Whether a row is a running instance: fresh within `window` seconds (None: how old the beat is does not matter, 0.41),
    and (when alive / start_of are given) its pid exists with the recorded start time."""
    if window is not None and not _fresh(row, now, window):
        return False
    if alive is not None and not _pid_alive(alive, row["pid"]):
        return False
    return start_of is None or (bool(row["started"]) and start_of(row["pid"]) == row["started"])


def beat(conn, *, session_id, agent, conversation, nonce, pid, started, version, now, alive=None, start_of=None):
    """Record that instance `nonce` serves session_id. An instance that started before another live row of the same
    session does not overwrite it (returns False); rows of older instances, and rows that are expired, whose pid is
    dead or whose start time does not match (an instance that died without forget), are deleted."""
    others = conn.execute("SELECT * FROM inboxes WHERE session_id = ? AND nonce != ?", (session_id, nonce)).fetchall()
    for other in others:
        if not _live(other, now, alive, start_of, HEARTBEAT_S):
            conn.execute("DELETE FROM inboxes WHERE nonce = ?", (other["nonce"],))
        elif (other["started"] or "") > (started or ""):
            return False
    conn.execute("DELETE FROM inboxes WHERE session_id = ? AND nonce != ?", (session_id, nonce))
    conn.execute("INSERT OR REPLACE INTO inboxes (session_id, nonce, agent, conversation, pid, started, version, at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (session_id, nonce, agent, conversation, pid, started, version, _iso(now)))
    return True


def forget(conn, nonce):
    conn.execute("DELETE FROM inboxes WHERE nonce = ?", (nonce,))


def forget_pid(conn, pid):
    """Delete every row of process pid: it still runs, with the same start time, but no longer answers for a session
    (mcp_reload.stand_in after a swap that failed; the row is the one the program before the exec wrote)."""
    conn.execute("DELETE FROM inboxes WHERE pid = ?", (pid,))


def _version_ok(v):
    try:
        return tuple(int(x) for x in (v or "").split(".")[:2]) >= MIN_VERSION
    except ValueError:
        return False


def _pid_alive(alive, pid):
    try:
        alive(pid, 0)
    except PermissionError:
        return True  # exists, owned by someone else
    except (OSError, TypeError, ValueError):
        return False
    return True


def valid(conn, *, session_id, now, alive=os.kill, start_of=procs.start_time, channel=False, local=False):
    """The newest heartbeat of session_id whose process is alive with the recorded start time (a reused pid has another
    start time; a start time that cannot be read is no match), and that comes from sampan 0.17 or later; else None. How old
    the beat is does not count (0.41: a server busy or stuck for minutes is still there; a doorbell nobody answers falls
    back to the full text in doorbell.settle_ring). channel: only one that knows the channel rules; local:
    only one that knows the local channel rules.
    The conversation the heartbeat records is NOT compared (0.39.5): the server keeps running across /clear and /resume, and
    a sender finds the target by session id and process, never by conversation. Who a local-channel member is stays decided
    by the status row's conversation (channel_local._identity_problem), not by this row."""
    try:
        rows = conn.execute("SELECT * FROM inboxes WHERE session_id = ? ORDER BY at DESC", (session_id,)).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        v = row["version"] or ""
        if not ((LOCAL_MARK in v if local else CHANNEL_MARK in v) if (channel or local) else _version_ok(v)):
            continue
        if _live(row, now, alive, start_of) and row["started"]:
            return row
    return None
