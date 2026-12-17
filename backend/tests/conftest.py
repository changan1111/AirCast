import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SESSION_DIR = Path(tempfile.mkdtemp(prefix="aircast_test_"))
NAS = SESSION_DIR / "nas"
DATA = SESSION_DIR / "data"
TEST_DB = os.environ.get("AIRCAST_TEST_DB", "postgresql://aircast:aircast_test@127.0.0.1:5432/aircast_test")
ADMIN_DB = os.environ.get("AIRCAST_TEST_ADMIN_DB", "postgresql://aircast:aircast_test@127.0.0.1:5432/aircast")

os.environ.update({
    "AIRCAST_DATABASE_URL": TEST_DB, "AIRCAST_NAS_ROOT": str(NAS), "AIRCAST_DATA_DIR": str(DATA),
    "AIRCAST_COOKIE_SECURE": "false", "AIRCAST_NAS_REQUIRE_READONLY": "false", "AIRCAST_STABLE_SECONDS": "0",
    "AIRCAST_MAX_CONCURRENT_FFMPEG": "2", "AIRCAST_JOB_RETRY_BACKOFF_S": "1", "AIRCAST_MIN_FREE_GB": "0.1",
    "AIRCAST_EXPORT_X264_PRESET": "ultrafast", "AIRCAST_JOB_LEASE_S": "6",
    "AIRCAST_TOKEN_ENC_KEY": __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
    "AIRCAST_PUBLIC_BASE_URL": "https://aircast.test", "AIRCAST_GOOGLE_CLIENT_ID": "gid", "AIRCAST_GOOGLE_CLIENT_SECRET": "gsecret",
    "AIRCAST_X_CLIENT_ID": "xid", "AIRCAST_X_CLIENT_SECRET": "xsecret", "AIRCAST_META_APP_ID": "mid", "AIRCAST_META_APP_SECRET": "msecret",
})
sys.path.insert(0, str(ROOT / "tools"))

import psycopg  # noqa: E402

from app import db, security  # noqa: E402
from app.config import get_settings  # noqa: E402

CACHE = Path(os.environ.get("AIRCAST_SYN_CACHE", "/tmp/aircast_syn_cache"))
ACC_ROWS = {}


def pytest_configure(config):
    config.addinivalue_line("markers", "acc(id, name, input, expected): acceptance metadata")


class Acc:
    def __init__(self):
        self.actual = ""
        self.evidence = ""


@pytest.fixture
def acc(request):
    a = Acc()
    request.node._acc = a
    return a


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" and not (rep.when == "setup" and rep.failed):
        return
    m = item.get_closest_marker("acc")
    if not m:
        return
    a = getattr(item, "_acc", Acc())
    tid, name, inp, exp = (list(m.args) + [""] * 4)[:4]
    status = "PASS" if rep.passed else ("SKIP" if rep.skipped else "FAIL")
    actual = a.actual or ("as expected" if rep.passed else "")
    if rep.failed:
        actual = (actual + " | " if actual else "") + str(rep.longrepr)[-400:].replace("\n", " ")
    ACC_ROWS[tid] = {"id": tid, "name": name, "input": inp, "expected": exp, "actual": actual,
                     "status": status, "evidence": "%s %s" % (item.nodeid, a.evidence)}


def pytest_sessionfinish(session, exitstatus):
    out = ROOT / "acceptance" / "evidence.json"
    out.parent.mkdir(exist_ok=True)
    merged = {}
    if out.exists():                       # several pytest invocations may contribute to one evidence file
        try:
            merged = {r["id"]: r for r in json.load(open(str(out)))}
        except Exception:
            merged = {}
    merged.update(ACC_ROWS)
    json.dump(sorted(merged.values(), key=lambda r: r["id"]), open(str(out), "w"), indent=1)


def _fresh_db():
    with psycopg.connect(ADMIN_DB, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS aircast_test WITH (FORCE)")
        c.execute("CREATE DATABASE aircast_test")
    db.migrate(TEST_DB)


def hash_tree(root):
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as f:
                while True:
                    b = f.read(1 << 20)
                    if not b:
                        break
                    h.update(b)
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns, h.hexdigest())
    return out


@pytest.fixture(scope="session", autouse=True)
def environment():
    import make_synthetic_samples as M
    if not (CACHE / "chunks/chunk_a.mxf").exists() or not (CACHE / "long/long_1080i25.mxf").exists():
        M.make_all(str(CACHE), 8, 40)
    shutil.copytree(str(CACHE), str(NAS))
    # mtimes: chunk order a < b < c; every file old
    base = time.time() - 3600
    for i, f in enumerate(["chunks/chunk_a.mxf", "chunks/chunk_b.mxf", "chunks/chunk_c_after_gap.mxf",
                           "misc/syn_1080i2997_df.mxf", "misc/audio_only.mxf", "long/long_1080i25.mxf"]):
        os.utime(NAS / f, (base + i * 30, base + i * 30))
    # a truncated copy of chunk_a under another series = "corrupt recording"
    (NAS / "corrupt").mkdir()
    data = (NAS / "chunks/chunk_a.mxf").read_bytes()
    (NAS / "corrupt/truncated.mxf").write_bytes(data[: int(len(data) * 0.55)])
    os.utime(NAS / "corrupt/truncated.mxf", (base, base))
    DATA.mkdir(parents=True, exist_ok=True)
    get_settings().ensure_dirs()
    _fresh_db()
    pre = hash_tree(NAS)
    pytest.nas_hashes_before = pre
    with db.conn() as c:
        for u, role in (("admin1", "admin"), ("ed1", "editor"), ("ed2", "editor"), ("ed3", "editor"), ("appr", "approver")):
            c.execute("INSERT INTO users(username, display_name, password_hash, role) VALUES (%s,%s,%s,%s)",
                      (u, u.title(), security.hash_password("Passw0rd-Long-1"), role))
    from app.services_indexer import scan_once
    scan_once()          # first sighting
    time.sleep(0.2)
    scan_once()          # stable (window 0) -> validate
    drain_jobs()
    yield
    db.close_pool()


def drain_jobs(max_jobs=50):
    """Run queued jobs synchronously in this process."""
    from app import worker
    from app import services_jobs as jobs
    n = 0
    while n < max_jobs:
        with db.conn() as c:
            j = jobs.claim(c, "test-inline")
        if not j:
            break
        worker.run_job(j)
        n += 1
    return n


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def login(client, username="ed1", password="Passw0rd-Long-1"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r.json()


def rec_id(filename):
    with db.conn() as c:
        return c.execute("SELECT id FROM recordings WHERE filename=%s", (filename,)).fetchone()["id"]


class WorkerThreads:
    def __init__(self, n=2):
        from app import worker
        self.stop = threading.Event()
        self.threads = [threading.Thread(target=worker._loop, args=(self.stop,), daemon=True) for _ in range(n)]

    def __enter__(self):
        for t in self.threads:
            t.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        for t in self.threads:
            t.join(timeout=60)


def wait_export(client, eid, states=("ready", "failed", "cancelled"), timeout=240):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get("/api/exports/%d" % eid).json()
        if r["state"] in states:
            return r
        time.sleep(0.5)
    raise AssertionError("export %s did not finish: %s" % (eid, r))
