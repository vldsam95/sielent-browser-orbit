"""Single-blog WordPress.com authorization-code and publication adapter."""

import html
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from social.db import connect

ORIGIN = "https://public-api.wordpress.com"
OAUTH = (ORIGIN + "/oauth2/authorize", ORIGIN + "/oauth2/token", "sites posts")


def _hostname(value):
    parsed = urlsplit(value if "://" in value else "https://" + value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.port
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected the site homepage")
    host = parsed.hostname.rstrip(".").encode("idna").decode().lower()
    if not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s)
        for s in host.split(".")
    ):
        raise ValueError("Invalid hostname")
    return host


def target_site(profile):
    value = (profile.get("url") or profile["handle"]).strip()
    if (
        not profile.get("url")
        and value.isascii()
        and value.isdigit()
        and int(value) > 0
    ):
        return value
    try:
        host = _hostname(value)
        return host if "." in host else host + ".wordpress.com"
    except (ValueError, UnicodeError):
        raise HTTPException(
            422, "יש להזין את כתובת הבית של הבלוג או את מזהה אתר WordPress.com"
        ) from None


def verify(tokens, profile):
    blog_id = str(tokens.get("blog_id", ""))
    if (
        not re.fullmatch(r"[1-9][0-9]{0,19}", blog_id)
        or not tokens.get("access_token")
        or str(tokens.get("token_type", "bearer")).lower() != "bearer"
    ):
        raise HTTPException(409, "נדרשת הרשאה לבלוג מסוים")
    expected = target_site(profile)
    oauth_host = _hostname(tokens["blog_url"])
    if expected not in (blog_id, oauth_host):
        raise HTTPException(409, "הבלוג שאושר שונה מהבלוג בפרופיל")
    resp = httpx.get(
        f"{ORIGIN}/rest/v1.1/sites/{blog_id}",
        params={"fields": "ID,URL,capabilities,user_can_manage"},
        headers={"Authorization": "Bearer " + tokens["access_token"]},
        timeout=8,
    )
    resp.raise_for_status()
    site = resp.json()
    if str(site["ID"]) != blog_id or _hostname(site["URL"]) != oauth_host:
        raise HTTPException(409, "זהות הבלוג השתנתה במהלך החיבור")
    caps = site.get("capabilities") or {}
    if not (
        (isinstance(caps, dict) and caps.get("publish_posts") is True)
        or site.get("user_can_manage") is True
    ):
        raise HTTPException(403, "נדרשת הרשאת פרסום לבלוג")
    return oauth_host, blog_id


def _send(tokens, row, draft):
    from social.connectors import PublishError, retry_seconds

    blog_id = row["remote_id"]
    if not re.fullmatch(r"[1-9][0-9]{0,19}", blog_id):
        raise PublishError("manual", "Reconnect WordPress.com")
    # Draft bodies are plain text in the dashboard. Escape before sending to WP's HTML field.
    content = "<p>" + html.escape(draft["body"]).replace("\n", "<br>") + "</p>"
    try:
        response = httpx.post(
            f"{ORIGIN}/rest/v1.1/sites/{blog_id}/posts/new",
            headers={"Authorization": "Bearer " + tokens["access_token"]},
            data={
                "title": html.escape(draft["title"]),
                "content": content,
                "status": "publish",
                "type": "post",
            },
            params={"fields": "ID,site_ID,URL,status"},
            timeout=12,
        )
        if response.status_code == 429:
            raise PublishError(
                "retry",
                "WordPress.com rate limit",
                retry_seconds(response.headers.get("Retry-After")),
            )
        if response.status_code in (401, 403):
            raise PublishError("manual", "Reconnect WordPress.com")
        if (
            response.status_code >= 500
            or response.status_code == 408
            or 300 <= response.status_code < 400
        ):
            raise PublishError("uncertain", "Verify receipt on WordPress.com")
        if response.status_code >= 400:
            raise PublishError("failed", "WordPress.com rejected the draft")
        post = response.json()
        if (
            str(post["site_ID"]) != blog_id
            or post["status"] != "publish"
            or not str(post["ID"]).isdigit()
            or urlsplit(post["URL"]).hostname != row["identity"]
        ):
            raise ValueError("Receipt mismatch")
        return post["URL"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise PublishError("uncertain", "Verify receipt on WordPress.com") from None


def publish_wordpress(workspace_id, profile, draft):
    from social.connectors import PublishError, vault

    failure = None
    receipt = None
    with connect() as c:
        row = c.execute(
            """SELECT k.*,a.resume_at FROM connections k JOIN provider_apps a USING(workspace_id,provider,generation)
                      WHERE k.workspace_id=%s AND k.profile_id=%s AND k.provider='wordpress' AND k.healthy
                      FOR UPDATE OF k,a""",
            (workspace_id, profile["id"]),
        ).fetchone()
        if not row:
            raise PublishError("manual", "Connect WordPress.com")
        now = datetime.now(timezone.utc)
        if row["resume_at"] and row["resume_at"] > now:
            raise PublishError(
                "retry",
                "WordPress.com rate limit",
                int((row["resume_at"] - now).total_seconds()) + 1,
            )
        try:
            if row["expires_at"] and row["expires_at"] <= now:
                raise PublishError("manual", "Reconnect WordPress.com")
            tokens = json.loads(vault().decrypt(bytes(row["tokens"])))
            receipt = _send(tokens, row, draft)
        except PublishError as exc:
            failure = exc
            if exc.status == "manual":
                c.execute(
                    "UPDATE connections SET healthy=false WHERE workspace_id=%s AND profile_id=%s",
                    (workspace_id, profile["id"]),
                )
            if exc.status == "retry":
                c.execute(
                    """UPDATE provider_apps SET resume_at=now()+%s*interval '1 second'
                         WHERE workspace_id=%s AND provider='wordpress'""",
                    (min(exc.retry_after, 31536000), workspace_id),
                )
    if failure:
        raise failure
    return receipt
