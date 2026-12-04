"""Apply schema in one transaction. The first admin hash may be supplied on stdin."""

import argparse
import sys
from pathlib import Path
from .db import connect


SCHEMAS = ("auth", "domain", "agents", "connectors", "actions", "runtime", "runs", "hub")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--admin")
    opts = parser.parse_args()
    with connect() as c:
        c.execute("SELECT pg_advisory_xact_lock(871066567)")
        for name in SCHEMAS:
            c.execute(Path(__file__).with_name(name + ".sql").read_text())
        if opts.admin and not c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            admin_hash = sys.stdin.readline().strip()
            if not admin_hash.startswith("$argon2id$"):
                raise ValueError("Expected initial Argon2id hash from stdin")
            wid = c.execute(
                "INSERT INTO workspaces(name) VALUES('Orbit') RETURNING id"
            ).fetchone()["id"]
            c.execute(
                "INSERT INTO users(username,workspace_id,password_hash,role) VALUES(%s,%s,%s,'admin')",
                (opts.admin, wid, admin_hash),
            )


if __name__ == "__main__":
    main()
