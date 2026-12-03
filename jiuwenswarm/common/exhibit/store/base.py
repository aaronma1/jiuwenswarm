"""What every storage backend shares: the error, the id rule, the data limit and the lock.

The plugin (jwswarm-plugin-exhibit, plugin/exhibit/store/store.py) hands these to its backend as it loads it; here the
backends import them from this module instead, so the facade and its backends load as normal modules (also in the
PyInstaller build, which has no .py files to load by path).
"""

from __future__ import annotations

import threading
from typing import Any

import portalocker

from jiuwenswarm.common.exhibit import locate

EXHIBIT_ID_RE = locate.EXHIBIT_ID_RE
MAX_DATA_BYTES = 1_000_000  # saved data per exhibit
LOCK_TIMEOUT_SECONDS = 30


class ExhibitError(Exception):
    """A failure the exhibit tool reports to the agent (and the gateway to the viewer): an error_code and a message."""

    def __init__(self, error_code: str, error: str) -> None:
        super().__init__(error)
        self.error_code = error_code
        self.error = error


ToolFailure = ExhibitError  # the plugin's name for it


class _StoreLock:
    """Held around every read-change-write of stored data (the plugin's LOCK).

    The AgentServer (the exhibit tool) and the Gateway (the viewer's RPCs) both write exhibits, so besides the thread
    lock this takes a file lock, `<exhibits root>/.locks/store.lock`, shared by both processes. Re-entrant within a
    thread; the file lock is taken on the outermost entry, under the exhibits root of the tenant in effect then.
    """

    def __init__(self) -> None:
        self._thread_lock = threading.RLock()
        self._local = threading.local()

    def __enter__(self) -> "_StoreLock":
        self._thread_lock.acquire()
        depth = getattr(self._local, "depth", 0)
        if depth == 0:
            try:
                path = locate.exhibits_root() / ".locks" / "store.lock"
                path.parent.mkdir(parents=True, exist_ok=True)
                held = portalocker.Lock(str(path), mode="a", timeout=LOCK_TIMEOUT_SECONDS)
                held.acquire()
            except BaseException:
                self._thread_lock.release()
                raise
            self._local.held = held
        self._local.depth = depth + 1
        return self

    def __exit__(self, *exc: Any) -> None:
        self._local.depth -= 1
        try:
            if self._local.depth == 0:
                held, self._local.held = self._local.held, None
                held.release()
        finally:
            self._thread_lock.release()


LOCK = _StoreLock()
