"""Offline signed licences (Ed25519). No cloud: the customer's AirCast only holds the PUBLIC key and checks the file.

A licence is a small JSON file {"aircast_licence": 1, "payload": <base64url JSON>, "signature": <base64url>}. Editing any byte of it breaks the
signature. The payload says who it is for, when it expires, an optional user limit, what happens at expiry, and optionally which installation
(install_id) and/or computer (hardware_id) it is bound to.

States:  not_configured (no public key shipped: nothing enforced) | valid | expiring (<= 30 days left) | grace (expired, still within grace days:
everything works, loud warning) | expired (past grace: new exports/instant clips/publishing are refused if on_expiry=restrict) |
unlicensed (key configured, no licence installed) | invalid (bad signature, wrong installation/computer, not valid yet).
Signing in, viewing and downloading are never blocked, and nothing is ever deleted."""
import base64
import hashlib
import json
import platform
import re
import sys
import uuid
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi import HTTPException

from . import audit, db

PUBKEY_FILE = Path(__file__).with_name("license_pubkey.txt")
# Customer packages have the vendor public key written here by tools/make_customer_package.py. When set, the key file is ignored.
BUILTIN_PUBKEY = ""
WARN_DAYS = 30
FORMAT = 1


class LicenseError(Exception):
    pass


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def public_key_b64() -> str:
    """The shipped public key (base64 of the 32 raw bytes), or '' when licensing is not switched on."""
    if BUILTIN_PUBKEY:
        return BUILTIN_PUBKEY
    try:
        for line in PUBKEY_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    except OSError:
        pass
    return ""


def _real_today() -> date:
    return date.today()


def norm_id(s) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", s or "").upper()


def group_id(s: str) -> str:
    s = norm_id(s)
    return "-".join(s[i:i + 8] for i in range(0, len(s), 8))


@lru_cache(maxsize=1)
def hardware_id() -> str:
    """A stable id of THIS computer (not secret). Unreliable inside Docker or after major hardware changes: bind to it only when needed."""
    raw = ""
    try:
        if sys.platform.startswith("linux"):
            for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
                if Path(p).exists():
                    raw = Path(p).read_text().strip()
                    break
        elif sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                raw = str(winreg.QueryValueEx(k, "MachineGuid")[0])
        elif sys.platform == "darwin":
            import subprocess
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
            raw = m.group(1) if m else ""
    except Exception:
        raw = ""
    if not raw:
        raw = platform.node() + str(uuid.getnode())
    return group_id(hashlib.sha256(("aircast-hw-v1|" + raw).encode()).hexdigest()[:32])


# ------------------------------------------------------------------ the file format
def encode(payload: dict, private_key_b64: str) -> str:
    """Vendor side (tools/license_tool.py): sign a payload. The private key never ships with the product."""
    key = Ed25519PrivateKey.from_private_bytes(_b64d(private_key_b64))
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return json.dumps({"aircast_licence": FORMAT, "payload": _b64e(body), "signature": _b64e(key.sign(body))}, indent=1)


def verify(text: str, pub_b64: str = None) -> dict:
    """Check a licence file against the public key and return its payload. Raises LicenseError with a plain-language reason."""
    pub_b64 = public_key_b64() if pub_b64 is None else pub_b64
    if not pub_b64:
        raise LicenseError("licensing is not switched on in this build")
    try:
        doc = json.loads((text or "").strip())
        body, sig = _b64d(doc["payload"]), _b64d(doc["signature"])
        if doc.get("aircast_licence") != FORMAT:
            raise ValueError("format")
    except Exception:
        raise LicenseError("this is not a valid AirCast licence file")
    try:
        Ed25519PublicKey.from_public_bytes(_b64d(pub_b64)).verify(sig, body)
    except (InvalidSignature, ValueError):
        raise LicenseError("the licence signature is not valid (the file was changed, or it was not issued for this product)")
    try:
        p = json.loads(body)
        out = {
            "licence_id": str(p.get("licence_id") or ""), "customer": str(p["customer"])[:200], "kind": str(p.get("kind") or "paid")[:20],
            "issued": date.fromisoformat(p["issued"]), "expires": date.fromisoformat(p["expires"]),
            "grace_days": int(p.get("grace_days", 14)), "on_expiry": str(p.get("on_expiry") or "restrict"),
            "max_users": int(p["max_users"]) if p.get("max_users") else None,
            "install_id": norm_id(p.get("install_id")) or None, "hardware_id": norm_id(p.get("hardware_id")) or None,
            "note": str(p.get("note") or "")[:300],
        }
    except Exception:
        raise LicenseError("the licence content is incomplete")
    if out["on_expiry"] not in ("restrict", "warn") or out["grace_days"] < 0 or out["expires"] < out["issued"]:
        raise LicenseError("the licence content is not valid")
    return out


# ------------------------------------------------------------------ this installation's state
def _row(c):
    return c.execute("SELECT * FROM license_state WHERE id=1").fetchone()


def effective_today(c, row=None):
    """Today, but never earlier than the latest date this installation has seen: setting the clock back gains nothing."""
    row = row or _row(c)
    real = _real_today()
    if real > row["last_seen"]:
        c.execute("UPDATE license_state SET last_seen=%s WHERE id=1", (real,))
        return real, False
    return row["last_seen"], real < row["last_seen"] - timedelta(days=1)


def current(c=None):
    """The licence state of this installation, plain data for the API and the checks."""
    if c is None:
        with db.conn() as cc:
            return current(cc)
    row = _row(c)
    today, rolled_back = effective_today(c, row)
    out = {"enforced": bool(public_key_b64()), "state": "not_configured", "blocking": False, "message": "", "customer": None, "kind": None,
           "expires": None, "days_left": None, "max_users": None, "licence_id": None, "issued": None, "grace_days": None, "on_expiry": None,
           "note": None, "install_id": group_id(row["install_id"]), "hardware_id": hardware_id(), "installed_at": row["installed_at"],
           "clock_warning": ("The computer's clock is earlier than a date AirCast has already seen. Dates are counted from the later one." if rolled_back else None)}
    if not out["enforced"]:
        out["message"] = "Licensing is not switched on in this build."
        return out
    if not row["licence"]:
        out.update(state="unlicensed", blocking=True, message="No licence is installed. Send the Install ID (Admin > Licence) to your supplier to get one.")
        return out
    try:
        p = verify(row["licence"])
    except LicenseError as e:
        out.update(state="invalid", blocking=True, message="The installed licence cannot be used: %s." % e)
        return out
    out.update(customer=p["customer"], kind=p["kind"], expires=p["expires"].isoformat(), issued=p["issued"].isoformat(), max_users=p["max_users"],
               licence_id=p["licence_id"], grace_days=p["grace_days"], on_expiry=p["on_expiry"], note=p["note"])
    if p["install_id"] and p["install_id"] != norm_id(row["install_id"]):
        out.update(state="invalid", blocking=True, message="This licence was issued for a different installation of AirCast.")
        return out
    if p["hardware_id"] and p["hardware_id"] != norm_id(hardware_id()):
        out.update(state="invalid", blocking=True, message="This licence was issued for a different computer.")
        return out
    if p["issued"] > today + timedelta(days=2):
        out.update(state="invalid", blocking=True, message="This licence is not valid yet (issued %s). Check the computer's date." % p["issued"].isoformat())
        return out
    left = (p["expires"] - today).days
    out["days_left"] = left
    name = "%s licence for %s" % ("Trial" if p["kind"] == "trial" else "Licence", p["customer"])
    if left >= 0:
        out["state"] = "valid" if left > WARN_DAYS else "expiring"
        out["message"] = ("%s is valid until %s." % (name, p["expires"].isoformat())) if left > WARN_DAYS else \
            ("%s expires in %d day%s (%s). Ask your supplier for a renewal." % (name, left, "" if left == 1 else "s", p["expires"].isoformat()))
    else:
        over = -left
        if over <= p["grace_days"]:
            out["state"] = "grace"
            out["message"] = "%s expired on %s. Everything still works for %d more day%s: renew now." % (name, p["expires"].isoformat(), p["grace_days"] - over + 1, "" if p["grace_days"] - over + 1 == 1 else "s")
        else:
            out["state"] = "expired"
            out["blocking"] = p["on_expiry"] == "restrict"
            out["message"] = ("%s expired on %s. New exports, instant clips and publishing are switched off until it is renewed. Signing in, viewing and downloading still work." % (name, p["expires"].isoformat())) \
                if out["blocking"] else ("%s expired on %s. Please renew." % (name, p["expires"].isoformat()))
    return out


def public(st):
    """What every signed-in user may see (banner)."""
    keys = ("enforced", "state", "blocking", "message", "customer", "kind", "expires", "days_left", "clock_warning")
    return {k: st[k] for k in keys}


def install(c, text, user, ip=None):
    """Admin pastes a licence: it must be genuine and meant for THIS installation, otherwise nothing is stored."""
    row = _row(c)
    try:
        p = verify(text)
    except LicenseError as e:
        raise HTTPException(422, "Licence not accepted: %s." % e)
    if p["install_id"] and p["install_id"] != norm_id(row["install_id"]):
        raise HTTPException(422, "Licence not accepted: it was issued for a different installation of AirCast (this one is %s)." % group_id(row["install_id"]))
    if p["hardware_id"] and p["hardware_id"] != norm_id(hardware_id()):
        raise HTTPException(422, "Licence not accepted: it was issued for a different computer (this one is %s)." % hardware_id())
    c.execute("UPDATE license_state SET licence=%s, installed_at=now(), installed_by=%s WHERE id=1", (text.strip(), user["id"]))
    audit.log(c, "license.installed", user=user, ip=ip, detail={"customer": p["customer"], "kind": p["kind"], "expires": p["expires"].isoformat(), "licence_id": p["licence_id"]})
    return current(c)


# ------------------------------------------------------------------ enforcement
def require_licensed():
    """FastAPI dependency for the actions a lapsed licence switches off (new exports, instant clips, publishing)."""
    with db.conn() as c:
        st = current(c)
    if st["blocking"]:
        raise HTTPException(403, {"code": "license_required", "message": st["message"]})


def check_user_slot(c):
    """The licence's user limit applies to creating or re-enabling users; existing users are never removed."""
    st = current(c)
    if st["max_users"] and st["state"] in ("valid", "expiring", "grace", "expired"):
        n = c.execute("SELECT count(*) AS n FROM users WHERE is_active").fetchone()["n"]
        if n >= st["max_users"]:
            raise HTTPException(409, "The licence allows %d active users. Disable a user first, or ask your supplier for a larger licence." % st["max_users"])
