"""Relay exactly one authorized browser callback to the CLI loopback listener."""

import asyncio
import hmac
from urllib.parse import parse_qs, urlsplit


class InvalidCallback(ValueError):
    pass


class Callback:
    def __init__(self, auth_url):
        query = parse_qs(urlsplit(auth_url).query)
        self.redirect = urlsplit(query["redirect_uri"][0])
        self.state = query["state"][0]
        if (
            self.redirect.scheme != "http"
            or self.redirect.hostname not in {"127.0.0.1", "localhost"}
            or self.redirect.port != 1455
            or self.redirect.path != "/auth/callback"
            or query.get("code_challenge_method") != ["S256"]
            or not query.get("code_challenge")
        ):
            raise InvalidCallback("Unexpected OAuth redirect")
        self.busy = False

    async def request(self, target):
        r, w = await asyncio.open_connection("127.0.0.1", self.redirect.port)
        try:
            w.write(
                f"GET {target} HTTP/1.1\r\nHost: {self.redirect.netloc}\r\nConnection: close\r\n\r\n".encode(
                    "ascii"
                )
            )
            await w.drain()
            headers = (
                (await r.readuntil(b"\r\n\r\n")).decode("iso-8859-1").split("\r\n")
            )
            return int(headers[0].split()[1]), next(
                (
                    line[10:]
                    for line in headers
                    if line.lower().startswith("location: ")
                ),
                "",
            )
        finally:
            w.close()
            await w.wait_closed()

    async def redeem(self, url):
        parsed = urlsplit(url)
        if (
            parsed.scheme != "http"
            or parsed.netloc not in {"127.0.0.1:1455", "localhost:1455"}
            or parsed.path != self.redirect.path
            or parsed.fragment
            or len(url) > 10000
            or any(c.isspace() or ord(c) < 32 for c in url)
        ):
            raise InvalidCallback("Invalid loopback callback URL")
        query = parse_qs(parsed.query)
        state = query.get("state", [])
        if (
            len(state) != 1
            or not hmac.compare_digest(state[0].encode(), self.state.encode())
            or (len(query.get("code", [])) != 1 and len(query.get("error", [])) != 1)
            or self.busy
        ):
            raise InvalidCallback(
                "OAuth callback does not match this sign-in, or was already submitted"
            )
        self.busy = True
        # The CLI exchanges the code using its private PKCE verifier. Its HTTP
        # response stays within the bridge; the browser receives no token or redirect.
        try:
            async with asyncio.timeout(45):
                status, location = await self.request(parsed.path + "?" + parsed.query)
                if status not in (301, 302, 303, 307, 308):
                    raise InvalidCallback("OpenAI did not complete the sign-in")
                local = urlsplit(location)
                if local.path == "/success" and (
                    not local.netloc
                    or local.netloc in {"127.0.0.1:1455", "localhost:1455"}
                ):
                    await self.request(local.path)
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            raise InvalidCallback(
                "The sign-in expired or the callback could not be completed"
            ) from None


async def tunnel(bridge, reader, writer):
    """TCP accepts only an HTTP callback. Docker publishes it on host loopback."""
    try:
        async with asyncio.timeout(7):
            headers = await reader.readuntil(b"\r\n\r\n")
        method, target, version = (
            headers.split(b"\r\n", 1)[0].decode("ascii").split(" ")
        )
        if (
            method != "GET"
            or version not in {"HTTP/1.1", "HTTP/1.0"}
            or not target.startswith("/auth/callback?")
        ):
            raise InvalidCallback("Inactive callback")
        await bridge.redeem("http://127.0.0.1:1455" + target)
        status, message = (
            "200 OK",
            "Authorization received. Return to Orbit and check connection status.",
        )
    except (
        InvalidCallback,
        ValueError,
        TimeoutError,
        OSError,
        asyncio.IncompleteReadError,
    ):
        status, message = (
            "400 Bad Request",
            "This Orbit sign-in is inactive or invalid. Return to Orbit.",
        )
    try:
        body = message.encode()
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\nContent-Length: {len(body)}\r\n\r\n".encode()
            + body
        )
        await writer.drain()
    finally:
        writer.close()
