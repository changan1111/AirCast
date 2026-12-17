"""Disk and NAS health helpers."""
import os
import shutil
import threading

from .config import get_settings


def free_gb(path=None):
    s = get_settings()
    p = path or s.data_dir
    return shutil.disk_usage(str(p)).free / 1024 ** 3


def disk_ok(extra_gb=0.0):
    return free_gb() - extra_gb >= get_settings().min_free_gb


def nas_listing_ok(timeout=8.0):
    """True if the NAS root can be listed within the timeout (a hung mount must not hang the caller)."""
    s = get_settings()
    result = {}

    def probe():
        try:
            os.listdir(str(s.nas_root))
            result["ok"] = True
        except Exception as e:
            result["ok"] = False
            result["err"] = str(e)
    t = threading.Thread(target=probe, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return False, "NAS did not answer within %.0fs" % timeout
    return result.get("ok", False), result.get("err", "")


def nas_is_writable():
    """Best-effort: never writes anything."""
    s = get_settings()
    try:
        if os.access(str(s.nas_root), os.W_OK):
            return True
        with open("/proc/mounts") as f:
            best = None
            for line in f:
                p = line.split()
                if len(p) >= 4 and os.path.abspath(str(s.nas_root)).startswith(p[1]):
                    if best is None or len(p[1]) > len(best[1]):
                        best = p
        if best and "rw" in best[3].split(","):
            return True
    except Exception:
        pass
    return False
