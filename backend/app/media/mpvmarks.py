"""In/Out marks sent by the mpv script. Pure logic (no database, no web framework) so it can be tested alone.

The mpv script sends RAW FACTS: the file path as mpv sees it, and for each piece the time (seconds) of the first included
frame and of the LAST included frame. This module turns that into frame numbers. It is the single place where time becomes
a frame number, so the rule is the same for every editor PC.

Rule (same as the editor):  in_frame = round(in_time * fps)      (first included frame, counted from the first frame of the file)
                            out_exclusive = round(out_time * fps) + 1   (out_time is the LAST included frame; the stored end is EXCLUSIVE)
"""
import re
import unicodedata
from fractions import Fraction
from pathlib import PurePosixPath

MAX_STAGED = 50                 # most pieces one send may hold
FPS_TOLERANCE = 0.01            # the sent frame rate may differ from the file's by this much before we warn


class MarkError(ValueError):
    """An error with a message an editor can act on."""


# ---------------------------------------------------------------------------------------------- path mapping
def _is_windows_path(p):
    return bool(re.match(r"^[A-Za-z]:[\\/]", p)) or p.startswith("\\\\")


def _norm_windows(p):
    """Windows path -> forward slashes, drive letter upper-cased, no trailing slash. 'z:\\a\\b' -> 'Z:/a/b'."""
    p = p.replace("\\", "/")
    if re.match(r"^[A-Za-z]:", p):
        p = p[0].upper() + p[1:]
    while "//" in p[2:] and not p.startswith("//"):
        p = p[:2] + p[2:].replace("//", "/")
    return p.rstrip("/") if len(p) > 3 else p


def parse_mappings(text):
    """Server-side list of allowed PC prefixes is NOT needed: the PC sends the path already mapped to the server's NAS root
    by its own config (see mpv/script-opts/aircast.conf). This helper reads the 'prefix=target' lines of a mapping text so the
    same rule can be used on both sides and in tests. Lines starting with # and blank lines are ignored."""
    out = []
    for line in re.split(r"[\r\n;]+", text or ""):          # one mapping per line, or several separated by ;
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise MarkError("bad path mapping line (use PC_PREFIX=SERVER_PREFIX): %r" % line)
        a, b = line.split("=", 1)
        out.append((a.strip(), b.strip()))
    return out


def map_path(path, mappings):
    """Apply the first matching PC prefix -> server prefix mapping. Windows prefixes match case-insensitively and with / or \\.
    Returns the server-side path (POSIX style). Raises MarkError when nothing matches."""
    if not isinstance(path, str) or not path.strip():
        raise MarkError("no file path was sent")
    if "\x00" in path:
        raise MarkError("the file path is not valid")
    p = unicodedata.normalize("NFC", path.strip())
    for pc_prefix, srv_prefix in mappings:
        if _is_windows_path(pc_prefix):
            a, q = _norm_windows(pc_prefix), _norm_windows(p) if _is_windows_path(p) else None
            if q is None:
                continue
            if q.lower() == a.lower() or q.lower().startswith(a.lower().rstrip("/") + "/"):
                rest = q[len(a):].lstrip("/")
                return str(PurePosixPath(srv_prefix.rstrip("/") or "/") / rest) if rest else srv_prefix
        else:
            a = unicodedata.normalize("NFC", pc_prefix).rstrip("/")
            if p == a or p.startswith(a + "/"):
                rest = p[len(a):].lstrip("/")
                return str(PurePosixPath(srv_prefix.rstrip("/") or "/") / rest) if rest else srv_prefix
    return None


def rel_path_under_root(server_path, nas_root):
    """Path (already on the server's side) -> path relative to nas_root, with forward slashes.
    Refuses anything outside nas_root and anything with '..' segments (no path traversal)."""
    if not server_path:
        raise MarkError("the file is not inside the AirCast NAS folder")
    sp = server_path.replace("\\", "/")
    if any(seg == ".." for seg in sp.split("/")):
        raise MarkError("the file path is not allowed (contains '..')")
    root = str(nas_root).replace("\\", "/").rstrip("/")
    spn = str(PurePosixPath(sp))              # collapses '//' and '/./'
    if spn == root or not spn.startswith(root + "/"):
        raise MarkError("that file is not inside the AirCast NAS folder")
    rel = spn[len(root) + 1:]
    if not rel or rel.startswith("/"):
        raise MarkError("that file is not inside the AirCast NAS folder")
    return rel


def candidate_rel_paths(path_sent, nas_root, server_mappings=None):
    """The relative NAS paths a path from the PC could mean.

    The PC's own config already maps its drive (Z:\\recordings\\x.mxf) to the server's NAS root, so normally path_sent is a server
    path under nas_root. Because the script cannot know the server's root exactly, the server also accepts a path that is already
    relative ('INGEST/x.mxf'). `server_mappings` (optional text of PC_PREFIX=SERVER_PREFIX lines) is applied first when given.
    Returns a list (tried in order). Raises MarkError for unusable or unsafe input."""
    if not isinstance(path_sent, str) or not path_sent.strip():
        raise MarkError("no file path was sent")
    p = path_sent.strip()
    if "\x00" in p:
        raise MarkError("the file path is not valid")
    out = []
    if server_mappings:
        mapped = map_path(p, parse_mappings(server_mappings))
        if mapped:
            out.append(rel_path_under_root(mapped, nas_root))
    pn = p.replace("\\", "/")
    if any(seg == ".." for seg in pn.split("/")):
        raise MarkError("the file path is not allowed (contains '..')")
    if pn.startswith("/") or _is_windows_path(p):
        if not out:
            out.append(rel_path_under_root(pn, nas_root))
    else:
        out.append(str(PurePosixPath(pn)))
    # de-duplicate, keep order
    seen, res = set(), []
    for x in out:
        if x not in seen:
            seen.add(x)
            res.append(x)
    return res


# ---------------------------------------------------------------------------------------------- time -> frames
def fps_exact(fps_num, fps_den):
    return Fraction(int(fps_num), int(fps_den))


def fps_mismatch(sent_fps, file_fps):
    """True when the frame rate mpv reported differs from the file's by more than FPS_TOLERANCE (mpv may report 0 or None: no check)."""
    try:
        s = float(sent_fps)
    except (TypeError, ValueError):
        return False
    if s <= 0:
        return False
    return abs(s - float(file_fps)) > FPS_TOLERANCE


def time_to_frame(t, fps):
    """Seconds -> frame number, rounded to the nearest frame. t is a float with full precision; fps a Fraction.
    Fraction(float) is exact, so the only rounding is the final round-to-nearest (half to even avoided: floor(x + 1/2))."""
    x = Fraction(t) * Fraction(fps)
    return int((x + Fraction(1, 2)) // 1)


def convert_piece(in_time, out_time, fps, n_frames):
    """(in_time, out_time of the LAST included frame) -> (in_frame, out_exclusive) within the file.
    Raises MarkError in plain words when the range is wrong."""
    for name, v in (("In", in_time), ("Out", out_time)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
            raise MarkError("%s time is not a number" % name)
        if v < 0:
            raise MarkError("%s is before the start of the file" % name)
    a = time_to_frame(in_time, fps)
    b = time_to_frame(out_time, fps)          # last included frame
    if b < a:
        raise MarkError("Out is before In")
    out_excl = b + 1
    if n_frames is not None and out_excl > int(n_frames):
        raise MarkError("Out is past the end of the file (frame %d of %d)" % (b, int(n_frames)))
    if not (0 <= a < out_excl):
        raise MarkError("the range is empty")
    return a, out_excl


def convert_pieces(pieces, fps, n_frames):
    """List of {in_time, out_time} -> list of (in_frame, out_exclusive). Error messages say which piece is wrong."""
    if pieces is None:
        pieces = []
    if len(pieces) > MAX_STAGED:
        raise MarkError("too many pieces (%d). One send can hold %d" % (len(pieces), MAX_STAGED))
    out = []
    for i, p in enumerate(pieces, start=1):
        try:
            out.append(convert_piece(p.get("in_time"), p.get("out_time"), fps, n_frames))
        except MarkError as e:
            raise MarkError("piece %d: %s" % (i, e))
        except AttributeError:
            raise MarkError("piece %d: not a valid piece" % i)
    return out


# ---------------------------------------------------------------------------------------------- frame-accuracy gate
UNSAFE_CODECS_NOTE = "the frame number cannot be proven exact for this file type"


def accuracy_allowed(codec, container_ext, refuse_list):
    """tools/mpv_frame_check.py writes the file types it could NOT prove exact into AIRCAST_MPV_REFUSE_TYPES (comma list such as
    'mp4:hevc'). A piece for such a type is refused instead of saving a possibly wrong frame."""
    key = "%s:%s" % ((container_ext or "").lower().lstrip("."), (codec or "").lower())
    for item in (refuse_list or "").split(","):
        item = item.strip().lower()
        if item and (item == key or item == "*"):
            return False
    return True
