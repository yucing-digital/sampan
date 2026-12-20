"""sampan: save and reattach tmux sessions of Claude Code / Codex."""
import os as _os
from importlib.metadata import PackageNotFoundError as _NotFound
from importlib.metadata import version as _version


def _read_version():
    try:
        return _version("sampan")
    except _NotFound:
        return "unknown"


def _read_mtime():
    try:
        return _os.stat(__file__).st_mtime
    except OSError:
        return None


# What this process was started with, recorded before any other module of the package is imported: the tree tools refuse in a
# process that was started before an upgrade (its code is the old rules; see treegate.old_process_problem).
BOOT_VERSION = _read_version()
BOOT_INSTALLED_AT = _read_mtime()

