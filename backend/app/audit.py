"""Append-only audit trail helper."""
import json


def log(c, action, user=None, target_type=None, target_id=None, detail=None, ip=None, username=None):
    uid = user["id"] if user else None
    uname = user["username"] if user else username
    c.execute("INSERT INTO audit_log(user_id, username, action, target_type, target_id, detail, ip) "
              "VALUES (%s,%s,%s,%s,%s,%s,%s)",
              (uid, uname, action, target_type, None if target_id is None else str(target_id),
               json.dumps(detail or {}, default=str), ip))
