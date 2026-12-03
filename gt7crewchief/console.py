"""Terminal output: a live status line at the bottom with radio messages scrolling above it."""

from __future__ import annotations

import shutil
import sys
import threading

_lock = threading.Lock()
_status = ""
_enabled = False


def _width() -> int:
    return max(20, shutil.get_terminal_size((120, 24)).columns - 1)


def _clear() -> None:
    sys.stdout.write("\r" + " " * _width() + "\r")


def set_status(line: str) -> None:
    """Redraw the status line in place (cut to the terminal width so it never wraps)."""
    global _status, _enabled
    with _lock:
        _enabled = True
        _status = line[:_width()]
        _clear()
        sys.stdout.write(_status)
        sys.stdout.flush()


def log(text: str) -> None:
    """Print a message above the status line."""
    with _lock:
        if _enabled:
            _clear()
        sys.stdout.write(text + "\n")
        if _enabled:
            sys.stdout.write(_status)
        sys.stdout.flush()


def finish() -> None:
    """Leave the status line on screen and move to a fresh line."""
    global _enabled
    with _lock:
        if _enabled:
            sys.stdout.write("\n")
            sys.stdout.flush()
        _enabled = False
