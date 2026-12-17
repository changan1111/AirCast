"""Editor suggestions from the preview proxy. Nothing here cuts or changes a clip."""
import re
import statistics
import subprocess


def face_crop_pos(path, start_s, ratio, seconds=4.0, samples=8):
    """One fixed crop position centred on the largest face in a few frames. None if no face is found."""
    import cv2
    det = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if det.empty():
        raise RuntimeError("face detector file is missing: install opencv-python-headless below version 5")
    cap, centres, width, height = cv2.VideoCapture(path), [], 0, 0
    try:
        for k in range(samples):
            cap.set(cv2.CAP_PROP_POS_MSEC, (start_s + k * seconds / samples) * 1000)
            ok, frame = cap.read()
            if not ok:
                continue
            height, width = frame.shape[:2]
            faces = det.detectMultiScale(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), 1.15, 5, minSize=(height // 12, height // 12))
            if len(faces):
                x, _, w, h = max(faces, key=lambda f: f[2] * f[3])
                centres.append((x + w / 2) / width)
    finally:
        cap.release()
    if not centres:
        return None
    frac = min(1.0, ratio * height / width)
    return 0.5 if frac >= 1 else round(min(1.0, max(0.0, (statistics.median(centres) - frac / 2) / (1 - frac))), 4)


def pick_moments(levels, top=5, gap=20, over_db=6.0):
    """levels: one loudness value (dB) per second. Returns the seconds that stand out, loudest first."""
    if not levels:
        return []
    floor, out = statistics.median(levels) + over_db, []
    for sec in sorted(range(len(levels)), key=lambda i: -levels[i]):
        if levels[sec] < floor or len(out) >= top:
            break
        if all(abs(sec - o["second"]) >= gap for o in out):
            out.append({"second": sec, "above_typical_db": round(levels[sec] - floor + over_db, 1)})
    return out


def loud_moments(ffmpeg, path):
    r = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", path, "-vn", "-af",
                        "aresample=8000,asetnsamples=8000,astats=metadata=1:reset=1,"
                        "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=240, check=True)
    values = re.findall(r"RMS_level=(\S+)", r.stdout)
    return pick_moments([-120.0 if v in ("-inf", "nan") else float(v) for v in values])
