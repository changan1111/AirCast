VERSION = "1.11.0-dev"

# --- Windows: let Pillow find FriBiDi (needed for correct Tamil text; see vendor/win64/README.txt). Must run before anything imports PIL. ---
import os as _os
import sys as _sys


def _enable_windows_text_shaping():
    if _sys.platform != "win32":
        return
    d = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "vendor", "win64")
    if not _os.path.isfile(_os.path.join(d, "fribidi-0.dll")):
        return
    _os.environ["PATH"] = d + _os.pathsep + _os.environ.get("PATH", "")
    try:
        _os.add_dll_directory(d)
    except (AttributeError, OSError):
        pass


_enable_windows_text_shaping()
