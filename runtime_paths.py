"""Keep writable account data outside the executable's temporary bundle."""
import os
import contextlib
from pathlib import Path
import sys
import threading

_browser_lock = threading.Lock()


def data_dir(module_file: str) -> Path:
    if not getattr(sys, "frozen", False):
        return Path(module_file).absolute().parent
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    if not base.is_absolute():
        base = Path.home() / "AppData" / "Local"
    return base / "JNU-CourseKit"


@contextlib.contextmanager
def browser_environment():
    """Avoid passing the one-file bootloader's DLL directory to Windows browsers."""
    if sys.platform != "win32" or not hasattr(sys, "_MEIPASS"):
        yield
        return
    import ctypes
    set_dir = ctypes.windll.kernel32.SetDllDirectoryW
    with _browser_lock:
        set_dir(None)
        try:
            yield
        finally:
            set_dir(sys._MEIPASS)
