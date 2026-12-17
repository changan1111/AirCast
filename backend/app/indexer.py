"""Indexer process: scans the NAS periodically (read-only)."""
import json
import logging
import sys
import time

from . import db, VERSION
from .config import get_settings
from .services_indexer import scan_once
from .services_live import ensure_previews
from .services_pending import resolve_waiting
from .services_storage import nas_is_writable

log = logging.getLogger("aircast.indexer")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    if s.nas_require_readonly and nas_is_writable():
        log.error("NAS root %s is WRITABLE from this container; mount it read-only (':ro').", s.nas_root)
        sys.exit(2)
    log.info("indexer %s watching %s every %ss (stable window %ss)", VERSION, s.nas_root, s.scan_interval_s, s.stable_seconds)
    while True:
        try:
            st = scan_once()
            with db.conn() as c:
                c.execute("INSERT INTO system_state(key,value) VALUES ('indexer',%s) ON CONFLICT (key) DO UPDATE "
                          "SET value=EXCLUDED.value, updated_at=now()", (json.dumps(st),))
            if st["new"] or st["changed"] or st["accepted"] or st["rejected"] or st["missing"] or not st["nas_ok"]:
                log.info("scan: %s", st)
        except Exception:
            log.exception("scan failed")
        try:
            ensure_previews()
        except Exception:
            log.exception("starting live previews failed")
        try:
            made = resolve_waiting()
            if made:
                log.info("clip-when-finished: %d export(s) queued", made)
        except Exception:
            log.exception("resolving waiting clips failed")
        deadline = time.time() + s.scan_interval_s
        while time.time() < deadline:
            try:
                with db.conn() as c:
                    r = c.execute("DELETE FROM system_state WHERE key='scan_requested' RETURNING key").fetchone()
                if r:
                    break
            except Exception:
                pass
            time.sleep(2)


if __name__ == "__main__":
    main()
