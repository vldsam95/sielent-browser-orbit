"""ORBIT HQ CLI. The agent key is supplied through the local process environment."""

import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(
        description="Read ORBIT HQ and record internal persona work"
    )
    parser.add_argument(
        "--origin",
        default=os.getenv("ORBIT_ORIGIN"),
    )
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=50)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("brief")
    for name in (
        "persona",
        "claim",
        "complete",
        "draft",
        "scan",
        "observe",
        "resolve",
        "plan",
    ):
        cmd = sub.add_parser(name)
        cmd.add_argument("persona", type=int)
        if name in ("claim", "complete", "resolve"):
            cmd.add_argument("id", type=int)
        if name in ("complete", "draft", "scan", "observe", "plan"):
            cmd.add_argument(
                "--stdin",
                action="store_true",
                required=True,
                help="Read result text or JSON request on stdin",
            )
    args = parser.parse_args()
    if not args.origin:
        parser.error("Set ORBIT_ORIGIN or pass --origin")
    u = urlsplit(args.origin)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username
        or u.password
        or u.path not in ("", "/")
        or u.query
        or u.fragment
    ):
        parser.error("An HTTPS origin without a path or credentials is required")
    if (
        os.getenv("ORBIT_PINNED_ORIGIN")
        and args.origin.rstrip("/") != os.environ["ORBIT_PINNED_ORIGIN"]
    ):
        parser.error("The installed credential is restricted to its registered origin")
    key = os.getenv("ORBIT_AGENT_KEY")
    if not key:
        parser.error("Set ORBIT_AGENT_KEY in the process environment")
    origin = args.origin.rstrip("/")
    path = (
        "/hq/agent-brief"
        if args.command == "brief"
        else "/api/v2/personas/" + str(args.persona)
    )
    method = "GET"
    payload = None
    if args.command in ("brief", "persona"):
        path += "?limit=" + str(args.limit) + "&offset=" + str(args.offset)
    else:
        method = "POST"
        if args.command in ("claim", "complete"):
            path += "/tasks/" + str(args.id) + "/" + args.command
        elif args.command == "resolve":
            path += "/observations/" + str(args.id) + "/resolve"
        else:
            path += {
                "draft": "/drafts",
                "scan": "/scans",
                "observe": "/observations",
                "plan": "/tasks",
            }[args.command]
        payload = {}
        if getattr(args, "stdin", False):
            raw = sys.stdin.read(40000)
            payload = (
                {"result": raw.strip()}
                if args.command == "complete"
                else json.loads(raw)
            )
    req = Request(
        origin + path,
        method=method,
        headers={
            "Authorization": "Bearer " + key,
            "Origin": origin,
            "Content-Type": "application/json",
        },
        data=None if payload is None else json.dumps(payload).encode(),
    )
    try:
        with build_opener(NoRedirect).open(req, timeout=20) as response:
            print(
                json.dumps(
                    json.load(response),
                    ensure_ascii=sys.stdout.encoding.lower() not in ("utf-8", "utf8"),
                    indent=2,
                )
            )
    except HTTPError as exc:
        sys.exit(
            "ORBIT HTTP "
            + str(exc.code)
            + ". Check the grant, persona, input and current task lease."
        )
    except URLError:
        sys.exit(
            "ORBIT is unreachable. Check the recorded state before retrying a write."
        )


if __name__ == "__main__":
    main()
