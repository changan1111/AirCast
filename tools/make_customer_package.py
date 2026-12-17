#!/usr/bin/env python3
"""Build the zip you give to customers. It puts your PRODUCTION PUBLIC key into the zip only (your own source tree stays unlicensed, so your
local and test installations never need a licence). Leaves out the vendor tool, tests, settings files and anything that looks like a private key.

  python tools/make_customer_package.py --pubkey <PUBLIC_KEY_TEXT or FILE> [--out AirCast_customer.zip]

Without --pubkey it uses the key already in backend/app/license_pubkey.txt, and refuses if there is none (otherwise the package would ship
with licensing switched OFF)."""
import argparse
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"node_modules", "dist", "__pycache__", ".pytest_cache", ".venv", "logs", ".git"}
SKIP_FILES = {"license_tool.py", "make_customer_package.py", ".env", ".env.mac", ".env.windows"}


PUBKEY_PATH = ROOT / "backend/app/license_pubkey.txt"


def key_in(text):
    for x in text.splitlines():
        x = x.strip()
        if x and not x.startswith("#"):
            return x
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pubkey", help="the production public key (the text, or a file containing it)")
    ap.add_argument("--out", default="AirCast_customer.zip")
    a = ap.parse_args()
    key = ""
    if a.pubkey:
        pk = Path(a.pubkey).expanduser()
        key = key_in(pk.read_text()) if pk.is_file() else a.pubkey.strip()
    else:
        key = key_in(PUBKEY_PATH.read_text())
    if len(key) < 40 or " " in key:
        sys.exit("No valid public key. Give  --pubkey <key or file>  (the line printed by  python tools/license_tool.py keygen),\n"
                 "otherwise the package would ship with licensing switched OFF.")
    header = "".join(l for l in PUBKEY_PATH.read_text().splitlines(True) if l.startswith("#"))
    out = Path(a.out).resolve()
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(ROOT.rglob("*")):
            rel = f.relative_to(ROOT)
            if f.is_dir() or set(rel.parts) & SKIP_DIRS or f.name in SKIP_FILES or f.suffix in (".key", ".pem") or "private" in f.name.lower():
                continue
            if rel.parts[:2] == ("backend", "tests"):
                continue
            info = zipfile.ZipInfo.from_file(f, Path("aircast") / rel)
            data = (header + key + "\n").encode() if f == PUBKEY_PATH else f.read_bytes()
            if rel.as_posix() == "backend/app/license.py":
                marker = b'BUILTIN_PUBKEY = ""'
                if data.count(marker) != 1:
                    sys.exit("license.py has no empty BUILTIN_PUBKEY line: package not built correctly, do not ship it.")
                data = data.replace(marker, ('BUILTIN_PUBKEY = %r' % key).encode())
            z.writestr(info, data, zipfile.ZIP_DEFLATED)
            n += 1
    print("Customer package: %s (%d files). Licensing is ON in it; each customer needs a licence file from you.\nYour source tree was not changed." % (out, n))


if __name__ == "__main__":
    main()
