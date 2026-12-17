"""python -m app.cli migrate | create-user USERNAME ROLE | scan"""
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
            sys.exit("usage: python -m app.cli create-user USERNAME ROLE(admin|editor|approver) [DISPLAY NAME]")
        username, role = sys.argv[2].lower(), sys.argv[3]
        display = " ".join(sys.argv[4:]) or username
        import os
        pw = os.environ.get("AIRCAST_NEW_PASSWORD") or getpass.getpass("Password: ")
        security.check_password_policy(pw)
        with db.conn() as c:
            c.execute("INSERT INTO users(username, display_name, password_hash, role) VALUES (%s,%s,%s,%s)",
                      (username, display, security.hash_password(pw), role))
        print("created", username)
    elif cmd == "scan":
        from .services_indexer import scan_once
        print(scan_once())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
