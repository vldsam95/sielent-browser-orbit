#!/usr/bin/env python3
"""Orbit outbound desktop pilot. Python 3.10+; no local listener or browser access."""

import argparse
import getpass
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4


class NoRedirect(HTTPRedirectHandler):
    # A redirect to another origin must never receive the device bearer.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, server, token):
        url = urlsplit(server)
        loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or url.username
            or url.password
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or not (url.scheme == "https" or (loopback and url.scheme == "http"))
        ):
            raise ValueError(
                "Supply an HTTPS Orbit origin (HTTP is allowed on loopback for QA)."
            )
        self.base = server.rstrip("/") + "/runtime/v1"
        self.token = token
        self.opener = build_opener(NoRedirect)

    def call(self, path, data=None):
        raw = json.dumps(data).encode() if data is not None else None
        request = Request(
            self.base + path,
            data=raw,
            headers={
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with self.opener.open(request, timeout=12) as response:
            content = response.read(1024 * 1024 + 1)
            if len(content) > 1024 * 1024:
                raise ValueError("Unexpected response size")
            return json.loads(content)


class HarnessAdapter(Protocol):
    """The host advertises only capabilities implemented by its installed adapter."""

    capability: str

    def execute(self, client, run, fence): ...
    def cancel(self, client, run, fence): ...


class OrbitDraftAdapter:
    """A fixed adapter. Replace only with a reviewed implementation of its own capability."""

    capability = "orbit_draft"

    def execute(self, client, run, fence):
        # The server makes the private draft and records readback in the same transaction.
        return client.call("/runs/" + run["id"] + "/execute", fence)

    def cancel(self, client, run, fence):
        return client.call("/runs/" + run["id"] + "/cancel", fence)


def cycle(client, adapter: HarnessAdapter, epoch, identity, harness):
    lease = client.call(
        "/leases/acquire",
        {
            "epoch": epoch,
            "identity_id": identity,
            "request_key": str(uuid4()),
            "capability": adapter.capability,
        },
    )
    fence = {"identity_id": identity, "generation": lease["generation"], "epoch": epoch}
    control = f"/leases/{identity}/{lease['generation']}"
    try:
        claimed = client.call(
            "/runs/claim", dict(**fence, request_key=str(uuid4()), harness=harness)
        )["run"]
        if claimed is None:
            return None
        return adapter.execute(client, claimed, fence)
    finally:
        # This adapter never starts a browser or any child process. Release only
        # this specific generation; never attest to other adapters' local exit.
        client.call(control + "/release", {"epoch": epoch})
        client.call(control + "/stopped", {"epoch": epoch})


def run(client, identities, once, harness="orbit_bridge"):
    adapter = OrbitDraftAdapter()
    status = client.call("/status")
    live = client.call(
        "/connect", {"expected_epoch": status["epoch"], "instance_id": str(uuid4())}
    )
    epoch = live["epoch"]
    sequence = live["sequence"]
    try:
        with ThreadPoolExecutor(max_workers=live["capacity"]) as workers:
            jobs = {}
            while True:
                sequence += 1
                beat = client.call(
                    "/heartbeat",
                    {
                        "epoch": epoch,
                        "sequence": sequence,
                        "capabilities": [adapter.capability],
                    },
                )
                for identity, job in list(jobs.items()):
                    if job.done():
                        show_result(job.result())
                        del jobs[identity]
                # The orbit_draft adapter spawns no process. Only its previous
                # epoch can be safely acknowledged automatically on reconnection.
                for lease in live["leases"]:
                    if (
                        lease["identity_id"] in identities
                        and lease["epoch"] < epoch
                        and lease["capability"] == adapter.capability
                        and lease["state"] == "quarantined"
                    ):
                        client.call(
                            f"/leases/{lease['identity_id']}/{lease['generation']}/stopped",
                            {"epoch": epoch},
                        )
                live["leases"] = []
                idle = [i for i in identities if i not in jobs]
                assigned = []
                if (
                    idle
                    and not beat["paused"]
                    and adapter.capability in beat["capabilities"]
                ):
                    assigned = client.call(
                        "/runs/ready", {"epoch": epoch, "identity_ids": idle}
                    )["ready"]
                for identity in assigned:
                    jobs[identity] = workers.submit(
                        cycle, client, adapter, epoch, identity, harness
                    )
                if once:
                    for job in jobs.values():
                        show_result(job.result())
                    if not jobs:
                        print("No eligible queued action.", flush=True)
                    return
                time.sleep(15)
    finally:
        client.call("/disconnect", {"epoch": epoch})


def show_result(result):
    if result:
        print(
            "Run",
            result["id"],
            result["status"],
            "action",
            result["action_status"],
            flush=True,
        )


def supervise(client, identities, once):
    delay = 2
    while True:
        started = time.monotonic()
        try:
            return run(client, identities, once)
        except HTTPError as exc:
            if once or exc.code not in (408, 409, 429, 500, 502, 503, 504):
                raise
        except (URLError, TimeoutError, ConnectionError):
            if once:
                raise
        if time.monotonic() - started > 60:
            delay = 2
        print(
            f"Connection interrupted; checking server state again in {delay}s.",
            file=sys.stderr,
            flush=True,
        )
        time.sleep(delay)
        delay = min(60, delay * 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument(
        "--identity",
        type=int,
        action="append",
        required=True,
        help="repeat for other identities on this host",
    )
    parser.add_argument("--once", action="store_true")
    opts = parser.parse_args()
    if not 1 <= len(opts.identity) <= 128 or min(opts.identity) < 1:
        parser.error("Supply up to 128 positive identity IDs.")
    token = os.environ.get("ORBIT_HOST_TOKEN") or getpass.getpass("Orbit host token: ")
    try:
        supervise(
            Client(opts.server, token), list(dict.fromkeys(opts.identity)), opts.once
        )
    except HTTPError as exc:
        print(
            f"Orbit HTTP {exc.code}. Check the grant, connection and current lease in Orbit.",
            file=sys.stderr,
        )
        return 1
    except (ValueError, OSError, URLError):
        print(
            "Could not complete the exchange. Check the origin, connection and run history.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
