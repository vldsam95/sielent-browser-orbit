import hashlib
import ipaddress
import os
import secrets
from typing import Literal, Annotated
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints
from psycopg.errors import UniqueViolation
from .db import connect
from . import login_challenge

router = APIRouter(prefix="/api")
cookie = "__Host-social-session"
hasher = PasswordHasher(memory_cost=32768, time_cost=3, parallelism=1)
dummy = hasher.hash(secrets.token_urlsafe(32))
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=80,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
Password = Annotated[str, StringConstraints(min_length=1, max_length=256)]
NewPassword = Annotated[str, StringConstraints(min_length=12, max_length=256)]


class Login(BaseModel):
    username: Name
    password: Password
    challenge_token: Annotated[str, StringConstraints(max_length=512)] = ""
    challenge_answer: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=16)
    ] = ""


class NewUser(BaseModel):
    username: Name
    password: NewPassword
    role: Literal["editor", "viewer"]


class PasswordChange(BaseModel):
    current_password: Password
    new_password: NewPassword


class PasswordReset(BaseModel):
    new_password: NewPassword


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def matches(stored, password):
    try:
        return hasher.verify(stored, password)
    except VerificationError:
        return False


def actor(request: Request):
    token = request.cookies.get(cookie, "")
    if len(token) == 43:
        with connect() as c:
            row = c.execute(
                "SELECT u.id AS user_id,u.workspace_id,u.role,u.username FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.digest=%s AND s.expires_at>now() AND u.active",
                (digest(token),),
            ).fetchone()
            if row:
                if request.cookies.get("__Host-orbit-persona"):
                    raise HTTPException(403, "Open the owner browser profile")
                if os.getenv("ORBIT_HQ_MODE") == "1" and (
                    str(row["user_id"]) != os.getenv("SOCIAL_CODEX_OWNER", "1") or
                    str(row["workspace_id"]) != os.getenv("SOCIAL_CODEX_WORKSPACE", "1")
                ):
                    raise HTTPException(403, "Installation owner required")
                return row
    raise HTTPException(401, "נדרשת כניסה למערכת")


def editor(user=Depends(actor)):
    if user["role"] == "viewer":
        raise HTTPException(403, "נדרשת הרשאת עריכה")
    return user


def admin(user=Depends(actor)):
    if user["role"] != "admin":
        raise HTTPException(403, "נדרשת הרשאת מנהל")
    return user


def session(c, user_id, response):
    token = secrets.token_urlsafe(32)
    c.execute(
        "INSERT INTO sessions VALUES(%s,%s,now()+interval '12 hours')",
        (digest(token), user_id),
    )
    response.set_cookie(
        cookie,
        token,
        max_age=43200,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )


def client_ip(request):
    address = request.client.host if request.client else "127.0.0.1"
    try:
        return str(ipaddress.ip_address(address))
    except ValueError:
        return "127.0.0.1"


@router.get("/login-challenge")
def new_challenge(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return login_challenge.issue(client_ip(request))


@router.post("/login")
def login(data: Login, request: Request, response: Response):
    ip = client_ip(request)
    with connect() as c:
        c.execute(
            "INSERT INTO login_limits(ip) VALUES(%s) ON CONFLICT DO NOTHING", (ip,)
        )
        limits = c.execute(
            "SELECT blocked_until>now() AS blocked FROM login_limits WHERE ip=%s FOR UPDATE",
            (ip,),
        ).fetchone()
        if limits["blocked"]:
            raise HTTPException(429, "הכניסה נחסמה זמנית")
        c.execute(
            "UPDATE login_limits SET started_at=now(),attempts=0,blocked_until=NULL WHERE ip=%s AND (started_at<=now()-interval '15 minutes' OR blocked_until IS NOT NULL)",
            (ip,),
        )
        challenge_ok = login_challenge.consume(
            c, ip, data.challenge_token.strip(), data.challenge_answer
        )
        if challenge_ok:
            u = c.execute(
                "SELECT * FROM users WHERE lower(username)=lower(%s) FOR SHARE",
                (data.username,),
            ).fetchone()
            if (
                matches(u["password_hash"] if u else dummy, data.password)
                and u
                and u["active"]
            ):
                session(c, u["id"], response)
                c.execute(
                    "UPDATE login_limits SET attempts=0,started_at=now(),blocked_until=NULL WHERE ip=%s",
                    (ip,),
                )
                return {
                    "username": u["username"],
                    "workspace_id": u["workspace_id"],
                    "user_id": u["id"],
                    "role": u["role"],
                }
        c.execute(
            "UPDATE login_limits SET attempts=attempts+1,blocked_until=CASE WHEN attempts+1>=10 THEN now()+interval '2 hours' END WHERE ip=%s",
            (ip,),
        )
    message = (
        "פרטי הכניסה שגויים"
        if challenge_ok
        else "קוד האימות שגוי או פג תוקף. הזינו את הקוד החדש."
    )
    raise HTTPException(401, message)


@router.get("/me")
def me(user=Depends(actor)):
    return user


@router.post("/logout")
def logout(request: Request, response: Response):
    with connect() as c:
        c.execute(
            "DELETE FROM sessions WHERE digest=%s",
            (digest(request.cookies.get(cookie, "")),),
        )
    response.delete_cookie(cookie, secure=True, httponly=True, samesite="lax")
    return {"ok": True}


@router.post("/password")
def change_password(data: PasswordChange, response: Response, user=Depends(actor)):
    with connect() as c:
        row = c.execute(
            "SELECT password_hash FROM users WHERE id=%s FOR UPDATE", (user["user_id"],)
        ).fetchone()
        if not matches(row["password_hash"], data.current_password):
            raise HTTPException(400, "הסיסמה הנוכחית שגויה")
        c.execute(
            "UPDATE users SET password_hash=%s WHERE id=%s",
            (hasher.hash(data.new_password), user["user_id"]),
        )
        c.execute("DELETE FROM sessions WHERE user_id=%s", (user["user_id"],))
        session(c, user["user_id"], response)
    return {"ok": True}


@router.get("/users")
def users(user=Depends(admin)):
    with connect() as c:
        return c.execute(
            "SELECT id,username,role,active FROM users WHERE workspace_id=%s ORDER BY id",
            (user["workspace_id"],),
        ).fetchall()


@router.post("/users", status_code=201)
def create_user(data: NewUser, user=Depends(admin)):
    try:
        with connect() as c:
            return c.execute(
                "INSERT INTO users(workspace_id,username,password_hash,role) VALUES(%s,%s,%s,%s) RETURNING id,username,role,active",
                (
                    user["workspace_id"],
                    data.username,
                    hasher.hash(data.password),
                    data.role,
                ),
            ).fetchone()
    except UniqueViolation:
        raise HTTPException(409, "שם המשתמש כבר בשימוש") from None


@router.post("/users/{uid}/disable")
def disable(uid: int, user=Depends(admin)):
    with connect() as c:
        if not c.execute(
            "UPDATE users SET active=false WHERE workspace_id=%s AND id=%s AND role<>'admin' RETURNING id",
            (user["workspace_id"], uid),
        ).fetchone():
            raise HTTPException(404)
        c.execute("DELETE FROM sessions WHERE user_id=%s", (uid,))
    return {"ok": True}


@router.post("/users/{uid}/password")
def reset(uid: int, data: PasswordReset, user=Depends(admin)):
    with connect() as c:
        if not c.execute(
            "UPDATE users SET password_hash=%s WHERE workspace_id=%s AND id=%s AND role<>'admin' RETURNING id",
            (hasher.hash(data.new_password), user["workspace_id"], uid),
        ).fetchone():
            raise HTTPException(404)
        c.execute("DELETE FROM sessions WHERE user_id=%s", (uid,))
    return {"ok": True}
