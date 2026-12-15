import os
import time
from typing import List, Callable, Optional

_logs: List[str] = []
_listeners: List[Callable[[str], None]] = []

_LOG_FILENAME = "remove_clozes.log"
_LOG_MAX_BYTES = 1_000_000


_cached_log_path: Optional[str] = None
_log_path_resolved = False


def _log_file_path() -> Optional[str]:
    """Profile-local log file so logs survive outside the running process."""
    global _cached_log_path, _log_path_resolved
    if _log_path_resolved:
        return _cached_log_path
    _log_path_resolved = True
    try:
        from aqt import mw

        _cached_log_path = os.path.join(mw.pm.profileFolder(), _LOG_FILENAME)
    except Exception:
        _cached_log_path = None
    return _cached_log_path


def _append_to_log_file(formatted: str) -> None:
    path = _log_file_path()
    if not path:
        return
    try:
        mode = "a"
        try:
            if os.path.getsize(path) > _LOG_MAX_BYTES:
                mode = "w"
        except OSError:
            pass
        with open(path, mode, encoding="utf-8") as fh:
            fh.write(formatted + "\n")
    except Exception:
        pass


def log(message: str):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{timestamp}] {message}"
    _logs.append(formatted)
    _append_to_log_file(formatted)
    # Notify active UI listeners
    for listener in _listeners:
        try:
            listener(formatted)
        except Exception:
            pass

def get_logs() -> List[str]:
    return _logs

def clear_logs():
    _logs.clear()

def add_listener(callback: Callable[[str], None]):
    if callback not in _listeners:
        _listeners.append(callback)

def remove_listener(callback: Callable[[str], None]):
    if callback in _listeners:
        _listeners.remove(callback)
