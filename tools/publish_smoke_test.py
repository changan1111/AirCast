#!/usr/bin/env python3
"""Real-platform smoke test through a RUNNING AirCast server (the automated suite uses fakes; this is the proof against the real APIs).

  export AIRCAST_PASSWORD='...'
  python tools/publish_smoke_test.py --base https://aircast.example.org --user approver1 --export 42 --accounts 3,4 [--privacy private] [--yes]

Prerequisites: the export is APPROVED; publishing is switched on in Admin -> Publishing; the platform mode is `live`;
use TEST accounts or YouTube `private`. It prints what it will do, asks to confirm, publishes, waits, and reports.
Delete the test posts afterwards (AirCast never deletes anything on a platform). Exit code 0 only if every target published.
"""
import argparse
import os
import sys
import time

import httpx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--export", type=int, required=True)
    ap.add_argument("--accounts", required=True, help="comma-separated platform account ids (Admin -> Publishing)")
    ap.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private", help="YouTube only")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--insecure", action="store_true", help="accept the internal CA certificate")
    ap.add_argument("--timeout", type=int, default=1800)
    a = ap.parse_args()
    pw = os.environ.get("AIRCAST_PASSWORD") or sys.exit("set AIRCAST_PASSWORD")
    c = httpx.Client(base_url=a.base.rstrip("/"), verify=not a.insecure, timeout=60)
    r = c.post("/api/auth/login", json={"username": a.user, "password": pw})
    r.raise_for_status()
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    t = c.get("/api/publishing/targets").json()
    accts = {x["id"]: (p["platform"], p["mode"], x) for p in t["platforms"] for x in p["accounts"]}
    ids = [int(x) for x in a.accounts.split(",")]
    body = {"targets": []}
    for i in ids:
        plat, mode, acc = accts[i]
        tg = {"account_id": i}
        if plat == "youtube":
            tg["privacy"] = a.privacy
        body["targets"].append(tg)
        print("target %d: %s / %s  mode=%s  credentials=%s" % (i, plat, acc["label"], mode, acc["credential_status"]))
    prev = c.post("/api/exports/%d/publish/preview" % a.export, json=body)
    prev.raise_for_status()
    pj = prev.json()
    for p in pj["problems"]:
        print("BLOCKED:", p["message"])
    for tg in pj["targets"]:
        print("WILL SEND to %s [%s]: %s" % (tg["platform"], tg["mode"], tg["metadata"]))
        for w in tg["warnings"]:
            print("  warning:", w)
    if not pj["ok"]:
        sys.exit(2)
    if not a.yes and input("Publish now? type 'yes': ").strip() != "yes":
        sys.exit("aborted")
    r = c.post("/api/exports/%d/publish" % a.export, json=body)
    r.raise_for_status()
    pub_ids = [x["id"] for x in r.json()["items"]]
    t0, last = time.time(), {}
    while time.time() - t0 < a.timeout:
        states = {i: c.get("/api/publications/%d" % i).json() for i in pub_ids}
        for i, p in states.items():
            sig = (p["state"], p["last_error"])
            if last.get(i) != sig:
                print("[%s] %s #%d: %s %s" % (time.strftime("%H:%M:%S"), p["platform"], i, p["state"], p["external_url"] or p["last_error"] or ""))
                last[i] = sig
        if all(p["state"] in ("published", "failed", "cancelled", "needs_attention", "dry_run_done") for p in states.values()):
            break
        time.sleep(5)
    ok = all(p["state"] in ("published", "dry_run_done") for p in states.values())
    print("\nRESULT:", "ALL PUBLISHED" if ok else "PROBLEMS - see above")
    for p in states.values():
        print(" ", p["platform"], p["state"], p["external_url"] or p["last_error"])
    print("Remember to delete the test posts on the platforms.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
