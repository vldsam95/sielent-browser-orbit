"""An independently fetched, single-site WordPress.com receipt. No provider writes."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from time import monotonic
import hashlib
import json
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx

from social import domain
from social.wordpress import ORIGIN


@dataclass(frozen=True)
class Probe:
    action_id: int
    snapshot: str
    expected: dict
    endpoint: str | None
    token: str | None = field(repr=False)


@dataclass(frozen=True)
class Verdict:
    snapshot: str
    outcome: str
    detail: str
    observed: dict


def text_hash(value):
    return hashlib.sha256(
        value.replace("\r\n", "\n").replace("\r", "\n").strip().encode()
    ).hexdigest()


class RenderedText(HTMLParser):
    """Conservative plain-text comparison for Orbit's paragraph and line break formatter."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fragments = []

    def handle_starttag(self, tag, attrs):
        if tag not in ("p", "br") or attrs:
            raise ValueError("Content contains additional markup")
        if tag == "br":
            self.fragments.append("\n")

    def handle_endtag(self, tag):
        if tag == "p":
            self.fragments.append("\n")
        elif tag != "br":
            raise ValueError("Unexpected markup")

    def handle_data(self, data):
        self.fragments.append(data)


def _rendered(source):
    if not isinstance(source, str):
        raise ValueError()
    parsed = RenderedText()
    parsed.feed(source)
    parsed.close()
    return "".join(parsed.fragments)


def _url(value):
    domain.secure_url(value)
    p = urlsplit(value)
    if not p.hostname or "@" in p.netloc or p.port not in (443, None) or p.fragment:
        raise ValueError("Invalid HTTPS permalink")
    return p


def prepare_probe(row, draft, connection):
    from social.connectors import vault
    from cryptography.fernet import InvalidToken

    expected = {
        "draft_id": draft["id"],
        "revision": draft["revision"],
        "profile_id": row["profile_id"],
        "site_id": connection["remote_id"] if connection else None,
        "site_host": connection["identity"] if connection else None,
        "url": draft["url"],
        "title_sha256": text_hash(draft["title"]),
        "body_sha256": text_hash(draft["body"]),
        "published_at": draft["published_at"].isoformat(),
        "post_id": row["parameters"].get("post_id"),
    }
    endpoint = token = None
    try:
        if not connection or (
            connection["expires_at"]
            and connection["expires_at"] <= datetime.now(timezone.utc)
        ):
            raise ValueError()
        url = _url(draft["url"])
        if url.hostname != connection["identity"] or not re.fullmatch(
            r"[1-9][0-9]{0,19}", connection["remote_id"]
        ):
            raise ValueError()
        query = parse_qs(url.query)
        post_id = expected["post_id"] or query.get("p", [None])[0]
        if post_id is not None and re.fullmatch(r"[1-9][0-9]{0,19}", str(post_id)):
            selector = str(post_id)
        else:
            slug = unquote(url.path.rstrip("/").rsplit("/", 1)[-1])
            if (
                not slug
                or len(slug) > 200
                or "/" in slug
                or chr(92) in slug
                or slug in (".", "..")
            ):
                raise ValueError()
            selector = "slug:" + quote(slug, safe="")
        token = json.loads(vault().decrypt(bytes(connection["tokens"])))["access_token"]
        if not isinstance(token, str) or not token or len(token) > 8192:
            raise ValueError()
        endpoint = (
            f"{ORIGIN}/rest/v1.1/sites/{connection['remote_id']}/posts/{selector}"
        )
    except (InvalidToken, KeyError, TypeError, ValueError, UnicodeError):
        token = endpoint = None
    snapshot = hashlib.sha256(
        json.dumps(
            [
                row["id"],
                expected,
                connection and connection["generation"],
                endpoint,
                connection and hashlib.sha256(bytes(connection["tokens"])).hexdigest(),
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return Probe(row["id"], snapshot, expected, endpoint, token)


def fetch_wordpress(probe):
    unknown = lambda detail: Verdict(probe.snapshot, "uncertain", detail, {})
    if not probe.endpoint or not probe.token:
        return unknown(
            "An active connection and a matching, resolvable blog permalink are required"
        )
    try:
        deadline = monotonic() + 20
        with httpx.stream(
            "GET",
            probe.endpoint,
            params={
                "fields": "ID,site_ID,URL,status,date,title,content,author",
                "context": "display",
            },
            headers={"Authorization": "Bearer " + probe.token},
            timeout=8,
            follow_redirects=False,
        ) as response:
            if response.status_code != 200:
                return unknown(
                    f"Independent read unavailable (HTTP {response.status_code})"
                )
            buf = bytearray()
            for chunk in response.iter_bytes(16384):
                if monotonic() > deadline:
                    return unknown("Provider read deadline exceeded")
                if len(buf) + len(chunk) > 256 * 1024:
                    return unknown("Provider response exceeds the receipt size limit")
                buf.extend(chunk)
        post = json.loads(buf)
        post_id = str(post["ID"])
        if not re.fullmatch(r"[1-9][0-9]{0,19}", post_id):
            raise ValueError()
        url = _url(post["URL"])
        observed = {
            "post_id": post_id,
            "site_id": str(post["site_ID"]),
            "site_host": url.hostname,
            "url": post["URL"],
            "status": post["status"],
            "title_sha256": text_hash(_rendered(post["title"])),
            "body_sha256": text_hash(_rendered(post["content"])),
            "published_at": post["date"],
        }
        date = datetime.fromisoformat(post["date"])
        expected = probe.expected
        close = (
            abs(
                (
                    date - datetime.fromisoformat(expected["published_at"])
                ).total_seconds()
            )
            <= 600
        )
        # Site ID and hostname are bound at OAuth consent. This verifies a post on that blog;
        # an individual author's identity isn't inferred from a public display name.
        ok = (
            close
            and observed["status"] == "publish"
            and all(
                expected[k] == observed[k]
                for k in ("site_id", "site_host", "url", "title_sha256", "body_sha256")
            )
            and (not expected["post_id"] or post_id == str(expected["post_id"]))
        )
        return Verdict(
            probe.snapshot,
            "verified" if ok else "failed",
            "Verified publication on the configured blog"
            if ok
            else "Official post does not match this recorded publication",
            observed,
        )
    except (
        httpx.HTTPError,
        KeyError,
        ValueError,
        TypeError,
        UnicodeError,
        RecursionError,
    ):
        return unknown("Provider receipt could not be reliably compared")
