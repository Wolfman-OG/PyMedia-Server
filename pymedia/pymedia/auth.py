"""Users, password hashing and session tokens."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import Depends, HTTPException, Request

from . import db

ITERATIONS = 200_000


def hash_password(pw: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"pbkdf2${ITERATIONS}${salt}${h}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it)).hex()
        return hmac.compare_digest(calc, h)
    except ValueError:
        return False


def needs_setup() -> bool:
    return db.q1("SELECT COUNT(*) n FROM users")["n"] == 0


def create_user(username: str, password: str, is_admin: bool) -> int:
    username = username.strip()
    if not username or len(password) < 4:
        raise HTTPException(400, "Username required and password must be at least 4 characters")
    if db.q1("SELECT id FROM users WHERE username=?", (username,)):
        raise HTTPException(409, "That username is taken")
    return db.run(
        "INSERT INTO users(username,pw_hash,is_admin,created) VALUES(?,?,?,?)",
        (username, hash_password(password), int(is_admin), time.time()),
    )


def login(username: str, password: str) -> tuple[str, dict]:
    u = db.q1("SELECT * FROM users WHERE username=?", (username.strip(),))
    if not u or not check_password(password, u["pw_hash"]):
        raise HTTPException(401, "Wrong username or password")
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions(token,user_id,created) VALUES(?,?,?)", (token, u["id"], time.time()))
    return token, public_user(u)


def public_user(u: dict) -> dict:
    return {"id": u["id"], "username": u["username"], "is_admin": bool(u["is_admin"])}


def token_from_request(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.query_params.get("token") or request.cookies.get("pymedia_token")


def current_user(request: Request) -> dict:
    token = token_from_request(request)
    if token:
        u = db.q1(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (token,)
        )
        if u:
            return u
    raise HTTPException(401, "Not signed in")


def admin_user(user: dict = Depends(current_user)) -> dict:
    if not user["is_admin"]:
        raise HTTPException(403, "Admin only")
    return user
