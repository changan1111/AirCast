"""python -m app.cli migrate | create-user USERNAME ROLE[,ROLE...] | scan"""
import getpass
import sys

from . import db, security


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "migrate":
        done = db.migrate()
        print("applied:", done or "nothing to do")
    elif cmd == "create-user":
        if len(sys.argv) < 4:
            sys.exit("usage: python -m app.cli create-user USERNAME ROLE[,ROLE...] (admin|editor|approver, e.g. admin,editor) [DISPLAY NAME]")
        username = sys.argv[2].lower()
        roles = sorted({r.strip().lower() for r in sys.argv[3].split(",") if r.strip()})
        if not roles or any(r not in ("admin", "editor", "approver") for r in roles):
            sys.exit("ROLE must be one or more of admin, editor, approver (comma separated)")
        display = " ".join(sys.argv[4:]) or username
        import os
        pw = os.environ.get("AIRCAST_NEW_PASSWORD") or getpass.getpass("Password: ")
        security.check_password_policy(pw)
        with db.conn() as c:
            c.execute("INSERT INTO users(username, display_name, password_hash, role, roles) VALUES (%s,%s,%s,%s,%s)",
                      (username, display, security.hash_password(pw), roles[0], roles))
        print("created", username)
    elif cmd == "scan":
        from .services_indexer import scan_once
        print(scan_once())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close_pool()   # close the pool before Python exits (3.14 reports an error otherwise)
