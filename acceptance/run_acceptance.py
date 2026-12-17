#!/usr/bin/env python3
"""Run the backend test-suite and write ACCEPTANCE_REPORT.md (Test ID / Input / Expected / Actual / PASS-FAIL / Evidence).

  cd aircast && python acceptance/run_acceptance.py [--no-run]

Needs: PostgreSQL reachable (see backend/tests/conftest.py env AIRCAST_TEST_*), ffmpeg on PATH, pip install -r backend/requirements-dev.txt
"""
import json
import subprocess
import sys
import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVID = ROOT / "acceptance" / "evidence.json"

# master-prompt acceptance test number -> evidence ids from the suite
MAP = [
    (1, "Valid MXF input", ["T01"]), (2, "Unsupported MXF input", ["T02"]), (3, "Corrupted recording", ["T03"]),
    (4, "Accurate In/Out trimming", ["T04", "T04b"]), (5, "First-frame and last-frame accuracy", ["T05"]),
    (6, "Audio/video synchronization", ["T06"]), (7, "16:9 output", ["T07"]), (8, "9:16 output", ["T08"]),
    (9, "Three simultaneous editor sessions", ["T09"]), (10, "NAS disconnection", ["T10", "T10b"]),
    (11, "Server restart during processing", ["T11"]), (12, "Job recovery", ["T12"]),
    (13, "Publishing success", ["T13"]), (14, "Publishing failure", ["T14"]), (15, "Token expiry", ["T15"]),
    (16, "Retry without duplicate publication", ["T16"]), (17, "Original NAS file integrity", ["T17"]),
    (18, "Unauthorized access", ["T18"]), (19, "Storage exhaustion handling", ["T19"]), (20, "Complete audit history", ["T20"]),
]


def cell(x):
    return str(x).replace("|", "\\|").replace("\n", " ")[:700]


def main():
    if "--no-run" not in sys.argv:
        r = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"], cwd=str(ROOT / "backend"))
        print("pytest exit code", r.returncode)
    rows = {r["id"]: r for r in json.load(open(EVID))} if EVID.exists() else {}
    L = ["# AirCast Phase 1 + 2 + 3 - Acceptance report", "", "Generated %s from the automated suite (backend/tests). Evidence is from the SYNTHETIC media used by the suite "
         "(1080i25 and 29.97 DF MPEG-2 MXF, 2 mono audio tracks); it proves the code path, not your newsroom recordings. "
         "Real-media, real-NAS and real-browser checks are listed in docs/PRODUCTION_READINESS.md." % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "",
         "| # | Test | Test ID | Input | Expected | Actual | Result | Evidence |", "|---|---|---|---|---|---|---|---|"]
    npass = nfail = nna = 0
    for n, title, ids in MAP:
        if ids is None:
            L.append("| %d | %s | - | - | Phase 3 (publishing) | not implemented in Phase 1 | **N/A** | - |" % (n, title))
            nna += 1
            continue
        for i in ids:
            r = rows.get(i)
            if not r:
                L.append("| %d | %s | %s | - | - | no evidence (test not run) | **NOT RUN** | - |" % (n, title, i))
                nfail += 1
                continue
            L.append("| %d | %s | %s | %s | %s | %s | **%s** | %s |" % (n, title, i, cell(r["input"]), cell(r["expected"]), cell(r["actual"]), r["status"], cell(r["evidence"])))
            npass += r["status"] == "PASS"
            nfail += r["status"] != "PASS"
    P2 = [("Movable 9:16 crop (no stretching, manual position)", "P2-01"), ("Thumbnail select/upload", "P2-02"),
          ("Title, description, review checklist, approval", "P2-03"), ("Branding assets/templates (optional, admin-only)", "P2-04"),
          ("Branding on export: logo, Tamil lower-third, intro/outro", "P2-05"), ("Branding keeps frame accuracy", "P2-06"),
          ("P3: switches, approval gate, dry run", "P3-01"), ("P3: pre-flight", "P3-02"), ("P3: quota/switch-off deferral", "P3-03"),
          ("P3: credential protection", "P3-04"), ("P3: OAuth connect flows", "P3-05")]
    for title, i in P2:
        r = rows.get(i)
        if not r:
            L.append("| P2/P3 | %s | %s | - | - | no evidence (test not run) | **NOT RUN** | - |" % (title, i))
            nfail += 1
        else:
            L.append("| P2/P3 | %s | %s | %s | %s | %s | **%s** | %s |" % (title, i, cell(r["input"]), cell(r["expected"]), cell(r["actual"]), r["status"], cell(r["evidence"])))
            npass += r["status"] == "PASS"
            nfail += r["status"] != "PASS"
    shown = {x for _, _, ids in MAP if ids for x in ids} | {i for _, i in P2}
    extra = [r for i, r in rows.items() if i not in shown]
    for r in extra:
        L.append("| + | %s | %s | %s | %s | %s | **%s** | %s |" % (cell(r["name"]), r["id"], cell(r["input"]), cell(r["expected"]), cell(r["actual"]), r["status"], cell(r["evidence"])))
        npass += r["status"] == "PASS"
        nfail += r["status"] != "PASS"
    L += ["", "**Summary:** %d PASS, %d FAIL/NOT RUN, %d N/A." % (npass, nfail, nna), "",
          "Phase 1 is NOT declared production-ready by this report alone: see docs/PRODUCTION_READINESS.md (real-media tests, NAS load, security review, restore drill)."]
    out = ROOT / "acceptance" / "ACCEPTANCE_REPORT.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print("written", out)


if __name__ == "__main__":
    main()
