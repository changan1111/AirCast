#!/usr/bin/env python3
"""AirCast licence tool: for the VENDOR only. Keep the private key safe and OFF the customer package.

  python tools/license_tool.py keygen [--dir ~/aircast-licence-keys]
        one time: creates the private key (keep secret, back it up) and prints the PUBLIC key to paste into backend/app/license_pubkey.txt

  python tools/license_tool.py sign --key PRIVATE_KEY_FILE --customer "Acme TV" --days 14 --kind trial --install-id XXXXXXXX-... --out acme-trial.aircast-licence
  python tools/license_tool.py sign --key PRIVATE_KEY_FILE --customer "Acme TV" --expires 2027-12-31 --install-id XXXXXXXX-... --max-users 10

  python tools/license_tool.py show LICENCE_FILE [--pub PUBLIC_KEY_OR_FILE]      check a licence and print what it says
"""
import argparse
import base64
import json
import os
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app import license as L  # noqa: E402


def keygen(a):
    d = Path(a.dir).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    f = d / "aircast_licence_private.key"
    if f.exists():
        sys.exit("A private key already exists at %s. Refusing to overwrite it (that would invalidate every licence you issued)." % f)
    k = Ed25519PrivateKey.generate()
    priv = base64.urlsafe_b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode().rstrip("=")
    pub = base64.urlsafe_b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode().rstrip("=")
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(priv + "\n")
    print("Private key written to:", f, "\n  KEEP IT SECRET and make a backup. Anyone who has it can issue licences. NEVER put it in the customer package.")
    print("\nPublic key (paste this one line into backend/app/license_pubkey.txt, then build the customer package):\n\n" + pub + "\n")


def sign(a):
    priv = Path(a.key).expanduser().read_text().strip()
    today = date.today()
    expires = date.fromisoformat(a.expires) if a.expires else today + timedelta(days=a.days)
    if expires < today:
        sys.exit("The expiry date is in the past.")
    p = {"licence_id": str(uuid.uuid4()), "customer": a.customer, "kind": a.kind, "issued": today.isoformat(), "expires": expires.isoformat(),
         "grace_days": a.grace_days, "on_expiry": a.on_expiry}
    if a.max_users:
        p["max_users"] = a.max_users
    if a.install_id:
        p["install_id"] = L.norm_id(a.install_id)
        if len(p["install_id"]) != 32:
            sys.exit("The Install ID looks wrong: it should be 32 letters/digits (shown in Admin > Licence).")
    if a.hardware_id:
        p["hardware_id"] = L.norm_id(a.hardware_id)
    if a.note:
        p["note"] = a.note
    text = L.encode(p, priv)
    out = Path(a.out or ("%s-%s.aircast-licence" % (a.customer.lower().replace(" ", "-"), expires.isoformat())))
    out.write_text(text)
    print("Licence written to %s\n  customer: %s   %s   expires: %s (+%d grace days, then %s)%s%s%s" % (
        out, a.customer, a.kind, expires, a.grace_days, "new exports/publishing blocked" if a.on_expiry == "restrict" else "warning only",
        "   users: %d" % a.max_users if a.max_users else "", "   bound to installation %s" % L.group_id(p["install_id"]) if a.install_id else "   (NOT bound to an installation: it works on any install)",
        "   bound to a computer" if a.hardware_id else ""))


def show(a):
    pub = a.pub or ""
    if pub and Path(pub).expanduser().is_file():
        pub = [x.strip() for x in Path(pub).expanduser().read_text().splitlines() if x.strip() and not x.startswith("#")][0]
    pub = pub or L.public_key_b64()
    p = L.verify(Path(a.file).read_text(), pub)
    for k, v in p.items():
        print("%-12s %s" % (k, v if v is not None else "-"))
    print("signature OK")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    k = sp.add_parser("keygen"); k.add_argument("--dir", default="~/aircast-licence-keys"); k.set_defaults(f=keygen)
    s = sp.add_parser("sign"); s.set_defaults(f=sign)
    s.add_argument("--key", required=True); s.add_argument("--customer", required=True)
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--expires"); g.add_argument("--days", type=int)
    s.add_argument("--kind", choices=["trial", "paid"], default="paid"); s.add_argument("--grace-days", type=int, default=14)
    s.add_argument("--on-expiry", choices=["restrict", "warn"], default="restrict"); s.add_argument("--max-users", type=int)
    s.add_argument("--install-id"); s.add_argument("--hardware-id"); s.add_argument("--note"); s.add_argument("--out")
    w = sp.add_parser("show"); w.add_argument("file"); w.add_argument("--pub"); w.set_defaults(f=show)
    a = ap.parse_args()
    try:
        a.f(a)
    except L.LicenseError as e:
        sys.exit("NOT VALID: %s" % e)


if __name__ == "__main__":
    main()
