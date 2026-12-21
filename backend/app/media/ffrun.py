"""Run FFmpeg with progress reporting, cancellation and a bounded stderr tail."""
import collections
import os
import re
import subprocess
import threading
import time


class FFResult:
    def __init__(self, rc, err_tail, frames, cancelled, elapsed):
        self.rc, self.err_tail, self.frames, self.cancelled, self.elapsed = rc, err_tail, frames, cancelled, elapsed


def lowered(n):
    """preexec_fn that lowers the CPU priority of the child (so preview windows come first). None when off or not supported (Windows)."""
    if not n or not hasattr(os, "nice"):
        return None
    return lambda: os.nice(int(n))


def run_ffmpeg(cmd, total_frames=None, on_progress=None, should_cancel=None, progress_interval=2.0, nice=0):
    cmd = list(cmd)
    cmd[4:4] = ["-progress", "pipe:1", "-nostats"]       # after: ffmpeg -hide_banner -nostdin -y
    t0 = time.time()
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, bufsize=1, universal_newlines=True, errors="replace", preexec_fn=lowered(nice))
    tail = collections.deque(maxlen=40)

    def drain():
        for line in p.stderr:
            tail.append(line.rstrip())
    th = threading.Thread(target=drain, daemon=True)
    th.start()
    frames, last_cb, cancelled = 0, 0.0, False
    try:
        for line in p.stdout:
            m = re.match(r"frame=\s*(\d+)", line)
            if m:
                frames = int(m.group(1))
            now = time.time()
            if now - last_cb >= progress_interval:
                last_cb = now
                if should_cancel and should_cancel():
                    cancelled = True
                    p.terminate()
                    break
                if on_progress:
                    on_progress(frames / float(total_frames) if total_frames else 0.0)
        if cancelled:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        else:
            p.wait()
    except Exception:
        p.kill()
        raise
    th.join(timeout=2)
    return FFResult(p.returncode, "\n".join(tail), frames, cancelled, time.time() - t0)


def ffmpeg_version_major_minor(ffmpeg):
    try:
        out = subprocess.run([ffmpeg, "-version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20).stdout.decode()
        m = re.search(r"ffmpeg version n?(\d+)\.(\d+)", out)
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return (99, 0)
