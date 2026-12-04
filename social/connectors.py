import base64
import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, quote

import httpx
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from psycopg.errors import UniqueViolation

from . import wordpress
from .auth import actor, admin, cookie, digest
from .db import connect

router = APIRouter(prefix="/api")
PROVIDERS = {
    "wordpress": wordpress.OAUTH,
    "tumblr": (
        "https://www.tumblr.com/oauth2/authorize",
        "https://api.tumblr.com/v2/oauth2/token",
        "basic write offline_access",
    ),
    "google": (
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "openid email",
    ),
}


def provider_for(platform):
    return "google" if platform in {"gmail", "google"} else platform


def vault():
    return Fernet(os.environ["VAULT_KEY"].encode())


def callback_url(provider):
    return os.environ["PUBLIC_ORIGIN"] + "/api/oauth/" + provider + "/callback"


def account(c, wid, pid, lock=False):
    row = c.execute(
        "SELECT id,persona_id,platform,handle,url FROM profiles WHERE workspace_id=%s AND id=%s"
        + (" FOR UPDATE" if lock else ""),
        (wid, pid),
    ).fetchone()
    if not row:
        raise HTTPException(404, "הפרופיל לא נמצא")
    return row


class AppData(BaseModel):
    client_id: str = Field(min_length=1, max_length=512, pattern=r"^[^\x00-\x20\x7f]+$")
    client_secret: str = Field(min_length=1, max_length=1024)


@router.get("/providers")
def providers(who=Depends(admin)):
    with connect() as c:
        installed = {
            r["provider"]
            for r in c.execute(
                "SELECT provider FROM provider_apps WHERE workspace_id=%s",
                (who["workspace_id"],),
            )
        }
    return [
        dict(provider=p, configured=p in installed, callback_url=callback_url(p))
        for p in PROVIDERS
    ]


@router.post("/providers/{provider}")
def configure(provider: str, data: AppData, who=Depends(admin)):
    if provider not in PROVIDERS:
        raise HTTPException(404)
    with connect() as c:
        c.execute(
            """INSERT INTO provider_apps(workspace_id,provider,client_id,secret) VALUES(%s,%s,%s,%s)
            ON CONFLICT(workspace_id,provider) DO UPDATE SET client_id=EXCLUDED.client_id,secret=EXCLUDED.secret,
            generation=provider_apps.generation+1""",
            (
                who["workspace_id"],
                provider,
                data.client_id,
                vault().encrypt(data.client_secret.encode()),
            ),
        )
    return {"configured": True}


@router.get("/connections/{pid}")
def status(pid: int, who=Depends(actor)):
    wid = who["workspace_id"]
    with connect() as c:
        p = account(c, wid, pid)
        provider = provider_for(p["platform"])
        row = (
            c.execute(
                """SELECT a.generation,k.identity,k.expires_at,k.healthy AND k.generation=a.generation AS connected
            FROM provider_apps a LEFT JOIN connections k ON k.workspace_id=a.workspace_id AND k.profile_id=%s AND k.provider=a.provider
            WHERE a.workspace_id=%s AND a.provider=%s""",
                (pid, wid, provider),
            ).fetchone()
            or {}
        )
    email = quote(p["handle"], safe="")
    return dict(
        profile=p,
        browser_path=f"/?connect_profile={pid}#profiles",
        provider=provider,
        configured=bool(row),
        connected=bool(row.get("connected")),
        identity=row.get("identity"),
        expires_at=row.get("expires_at"),
        authorize_url=None,
        login_url=(
            "https://accounts.google.com/AccountChooser?Email="
            + email
            + "&continue=https%3A%2F%2Fmail.google.com%2F"
            if provider == "google"
            else None
        ),
        password_url=(
            "https://myaccount.google.com/signinoptions/password?authuser=" + email
            if provider == "google"
            else None
        ),
    )


@router.post("/connections/{pid}/disconnect")
def disconnect(pid: int, who=Depends(admin)):
    with connect() as c:
        account(c, who["workspace_id"], pid, lock=True)
        c.execute(
            "DELETE FROM oauth_requests WHERE workspace_id=%s AND profile_id=%s",
            (who["workspace_id"], pid),
        )
        c.execute(
            "DELETE FROM connections WHERE workspace_id=%s AND profile_id=%s",
            (who["workspace_id"], pid),
        )
    return {"ok": True}


@router.post("/connections/{pid}/start")
def start(pid: int, request: Request, who=Depends(admin)):
    wid = who["workspace_id"]
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    with connect() as c:
        p = account(c, wid, pid, lock=True)
        provider = provider_for(p["platform"])
        app = c.execute(
            "SELECT client_id,generation FROM provider_apps WHERE workspace_id=%s AND provider=%s",
            (wid, provider),
        ).fetchone()
        if not app or provider not in PROVIDERS:
            raise HTTPException(409, "יש להגדיר אפליקציית OAuth בהגדרות")
        c.execute(
            "DELETE FROM oauth_requests WHERE expires_at<=now() OR (workspace_id=%s AND profile_id=%s)",
            (wid, pid),
        )
        c.execute(
            """INSERT INTO oauth_requests(digest,workspace_id,profile_id,user_id,session_digest,provider,generation,verifier,expires_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,now()+interval '10 minutes')""",
            (
                digest(state),
                wid,
                pid,
                who["user_id"],
                digest(request.cookies[cookie]),
                provider,
                app["generation"],
                verifier,
            ),
        )
    params = dict(
        client_id=app["client_id"],
        scope=PROVIDERS[provider][2],
        state=state,
        response_type="code",
        redirect_uri=callback_url(provider),
    )
    if provider == "wordpress":
        params["blog"] = wordpress.target_site(p)
    if provider == "google":
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        params.update(
            code_challenge=challenge,
            code_challenge_method="S256",
            prompt="select_account",
            login_hint=p["handle"],
        )
    return {"url": PROVIDERS[provider][0] + "?" + urlencode(params)}


def read_identity(provider, token, handle):
    headers = {"Authorization": "Bearer " + token}
    if provider == "google":
        response = httpx.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers=headers,
            timeout=8,
        )
        response.raise_for_status()
        user = response.json()
        if user.get("email_verified") and user["email"].casefold() == handle.casefold():
            return user["email"], user["sub"]
    else:
        response = httpx.get(
            "https://api.tumblr.com/v2/user/info", headers=headers, timeout=8
        )
        response.raise_for_status()
        name = handle.lower().lstrip("@").removesuffix(".tumblr.com")
        for blog in response.json()["response"]["user"]["blogs"]:
            if blog["name"].lower() == name and re.fullmatch(
                r"[a-zA-Z0-9-]+", blog["name"]
            ):
                return blog["name"], blog["uuid"]
    raise HTTPException(409, "החשבון שאושר אצל הספק שונה מחשבון הפרופיל")


def exchange(provider, app, fields):
    return httpx.post(
        PROVIDERS[provider][1],
        data={
            **fields,
            "client_id": app["client_id"],
            "client_secret": vault().decrypt(bytes(app["secret"])).decode(),
        },
        timeout=8,
    )


@router.get("/oauth/{provider}/callback")
def callback(
    provider: str, request: Request, state: str = "", code: str = "", who=Depends(admin)
):
    wid = who["workspace_id"]
    with connect() as c:
        req = c.execute(
            """UPDATE oauth_requests SET redeeming=true WHERE NOT redeeming AND digest=%s AND workspace_id=%s AND provider=%s AND user_id=%s
             AND session_digest=%s AND expires_at>now() RETURNING *""",
            (
                digest(state),
                wid,
                provider,
                who["user_id"],
                digest(request.cookies[cookie]),
            ),
        ).fetchone()
    if not req or not code:
        raise HTTPException(400, "האישור בוטל או פג תוקף הבקשה")
    with connect() as c:
        p = account(c, wid, req["profile_id"], lock=True)
        if not c.execute(
            "DELETE FROM oauth_requests WHERE digest=%s AND expires_at>now() RETURNING digest",
            (digest(state),),
        ).fetchone():
            raise HTTPException(409, "בקשת החיבור כבר אינה פעילה")
        app = c.execute(
            "SELECT * FROM provider_apps WHERE workspace_id=%s AND provider=%s AND generation=%s FOR SHARE",
            (wid, provider, req["generation"]),
        ).fetchone()
        if not app:
            raise HTTPException(409, "הגדרות החיבור השתנו")
        fields = dict(
            grant_type="authorization_code",
            code=code,
            redirect_uri=callback_url(provider),
        )
        if provider == "google":
            fields["code_verifier"] = req["verifier"]
        try:
            response = exchange(provider, app, fields)
            response.raise_for_status()
            tokens = response.json()
            if provider == "tumblr" and not {"basic", "write", "offline_access"} <= set(
                tokens.get("scope", "").split()
            ):
                raise HTTPException(403, "חסרות הרשאות Tumblr")
            identity, remote_id = (
                wordpress.verify(tokens, p)
                if provider == "wordpress"
                else read_identity(provider, tokens["access_token"], p["handle"])
            )
            # Google serves only as identity verification. Discard its access token.
            secret = (
                {k: tokens[k] for k in ("access_token", "refresh_token") if k in tokens}
                if provider in ("tumblr", "wordpress")
                else {}
            )
            expiry = (
                datetime.now(timezone.utc)
                + timedelta(seconds=int(tokens["expires_in"]))
                if provider != "google" and "expires_in" in tokens
                else None
            )
            if provider == "tumblr" and (not expiry or not secret.get("refresh_token")):
                raise HTTPException(502, "לא התקבלה הרשאה מתחדשת מ־Tumblr")
            c.execute(
                """INSERT INTO connections VALUES(%s,%s,%s,%s,%s,%s,%s,true,%s)
                    ON CONFLICT(workspace_id,profile_id) DO UPDATE SET identity=EXCLUDED.identity,remote_id=EXCLUDED.remote_id,
                    tokens=EXCLUDED.tokens,expires_at=EXCLUDED.expires_at,healthy=true,generation=EXCLUDED.generation""",
                (
                    wid,
                    req["profile_id"],
                    provider,
                    identity,
                    remote_id,
                    vault().encrypt(json.dumps(secret).encode()),
                    expiry,
                    app["generation"],
                ),
            )
        except UniqueViolation:
            raise HTTPException(409, "החשבון משויך כבר לפרופיל") from None
        except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError):
            raise HTTPException(
                502, "הספק לא השלים את החיבור. ניתן להתחיל שוב."
            ) from None
    return RedirectResponse("/#profiles", 303)


class PublishError(Exception):
    def __init__(self, status, message, retry_after=60):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def retry_seconds(value):
    try:
        delay = int(value)
    except (TypeError, ValueError):
        try:
            delay = (
                int(
                    (
                        parsedate_to_datetime(value) - datetime.now(timezone.utc)
                    ).total_seconds()
                )
                + 1
            )
        except (TypeError, ValueError, OverflowError):
            delay = 300
    return max(1, delay)


def publish_tumblr(workspace_id, profile, draft):
    # Persist refresh/health/cooldown updates even when the worker receives an error.
    failure = None
    published = None
    with connect() as c:
        row = c.execute(
            """SELECT k.*,a.client_id,a.secret,a.resume_at FROM connections k JOIN provider_apps a
             USING(workspace_id,provider,generation) WHERE k.workspace_id=%s AND k.profile_id=%s AND k.healthy AND k.provider='tumblr'
             FOR UPDATE OF k,a""",
            (workspace_id, profile["id"]),
        ).fetchone()
        if not row:
            raise PublishError("manual", "Tumblr authorization required")
        now = datetime.now(timezone.utc)
        if row["resume_at"] and row["resume_at"] > now:
            raise PublishError(
                "retry",
                "Tumblr rate limit",
                int((row["resume_at"] - now).total_seconds()) + 1,
            )
        tokens = json.loads(vault().decrypt(bytes(row["tokens"])))
        if row["expires_at"] <= now + timedelta(minutes=2):
            try:
                result = exchange(
                    "tumblr",
                    row,
                    dict(
                        grant_type="refresh_token",
                        refresh_token=tokens["refresh_token"],
                    ),
                )
                if result.status_code in (400, 401, 403):
                    failure = PublishError("manual", "Reconnect Tumblr")
                elif result.status_code == 429:
                    failure = PublishError(
                        "retry",
                        "Tumblr refresh rate limit",
                        retry_seconds(result.headers.get("Retry-After")),
                    )
                else:
                    result.raise_for_status()
                    updated = result.json()
                    tokens["access_token"] = updated["access_token"]
                    tokens["refresh_token"] = updated.get(
                        "refresh_token", tokens["refresh_token"]
                    )
                    expiry = now + timedelta(seconds=int(updated["expires_in"]))
                    c.execute(
                        "UPDATE connections SET tokens=%s,expires_at=%s WHERE workspace_id=%s AND profile_id=%s",
                        (
                            vault().encrypt(json.dumps(tokens).encode()),
                            expiry,
                            workspace_id,
                            profile["id"],
                        ),
                    )
            except (httpx.HTTPError, KeyError, ValueError):
                failure = PublishError("retry", "Tumblr token renewal unavailable")
        if not failure:
            try:
                api = (
                    "https://api.tumblr.com/v2/blog/"
                    + quote(row["remote_id"], safe="")
                    + "/posts"
                )
                blocks = [
                    dict(type="text", subtype="heading1", text=draft["title"]),
                    dict(type="text", text=draft["body"]),
                ]
                response = httpx.post(
                    api,
                    headers={"Authorization": "Bearer " + tokens["access_token"]},
                    json={"content": blocks, "state": "published"},
                    timeout=12,
                )
                if response.status_code == 429:
                    failure = PublishError(
                        "retry",
                        "Tumblr rate limit",
                        retry_seconds(response.headers.get("Retry-After")),
                    )
                elif response.status_code in (401, 403):
                    failure = PublishError(
                        "manual", "Tumblr needs authorization or account review"
                    )
                elif (
                    response.status_code >= 500
                    or response.status_code == 408
                    or 300 <= response.status_code < 400
                ):
                    failure = PublishError("uncertain", "Check Tumblr before retrying")
                elif response.status_code == 201:
                    post_id = str(response.json()["response"]["id"])
                    if not post_id.isdecimal():
                        raise ValueError()
                    published = (
                        "https://www.tumblr.com/"
                        + quote(row["identity"], safe="")
                        + "/"
                        + post_id
                    )
                else:
                    failure = PublishError(
                        "failed",
                        f"Tumblr rejected publication (HTTP {response.status_code})",
                    )
            except (httpx.HTTPError, KeyError, ValueError):
                failure = PublishError("uncertain", "Verify publication on Tumblr")
        if failure and failure.status == "manual":
            c.execute(
                "UPDATE connections SET healthy=false WHERE workspace_id=%s AND profile_id=%s",
                (workspace_id, profile["id"]),
            )
        if failure and failure.status == "retry":
            c.execute(
                "UPDATE provider_apps SET resume_at=now()+%s * interval '1 second' WHERE workspace_id=%s AND provider='tumblr'",
                (min(failure.retry_after, 31536000), workspace_id),
            )
    if failure:
        raise failure
    return published
