import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import bcrypt
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .constants import API_KEY_PREFIX, API_KEY_SCOPE_CODE, API_KEY_SCOPE_FULL, CODE_PATH, JOBS_PATH
from .db import get_db
from .models import ApiKey, Session, User
from .sync import as_utc

# Used to keep login timing equal for unknown usernames
_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt()).decode()
API_KEY_TOUCH_EVERY = timedelta(minutes=1)
API_KEY_HINT_LENGTH = 8


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), (password_hash or _DUMMY_HASH).encode()) and password_hash is not None
    except ValueError:
        return False


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def create_session(db: AsyncSession, response: Response, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    ttl = timedelta(days=settings.session_days)
    await db.execute(delete(Session).where(Session.expires_at < _now()))
    db.add(Session(token_hash=_sha(token), user_id=user_id, expires_at=_now() + ttl))
    await db.commit()
    response.set_cookie(
        settings.cookie_name,
        token,
        max_age=int(ttl.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


async def destroy_session(db: AsyncSession, request: Request, response: Response) -> None:
    token = request.cookies.get(settings.cookie_name)
    if token:
        await db.execute(delete(Session).where(Session.token_hash == _sha(token)))
        await db.commit()
    response.delete_cookie(settings.cookie_name, path="/")


async def _session_owner(db: AsyncSession, token: str | None) -> User | None:
    if not token:
        return None
    return await db.scalar(
        select(User).join(Session, Session.user_id == User.id).where(Session.token_hash == _sha(token), Session.expires_at > _now())
    )


class IssuedApiKey(NamedTuple):
    token: str
    token_hash: str
    hint: str


def issue_api_key() -> IssuedApiKey:
    token = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return IssuedApiKey(token, _sha(token), token[: len(API_KEY_PREFIX) + API_KEY_HINT_LENGTH])


def bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


async def api_key_owner(db: AsyncSession, token: str) -> tuple[ApiKey, User] | None:
    row = (await db.execute(select(ApiKey, User).join(User, User.id == ApiKey.user_id).where(ApiKey.token_hash == _sha(token)))).first()
    if row is None:
        return None
    key, user = row
    if key.last_used_at is None or _now() - as_utc(key.last_used_at) > API_KEY_TOUCH_EVERY:
        key.last_used_at = _now()
        await db.commit()
    return key, user


def scope_allows(scope: str, path: str) -> bool:
    if scope == API_KEY_SCOPE_FULL:
        return True
    base = CODE_PATH if scope == API_KEY_SCOPE_CODE else JOBS_PATH
    return path == base or path.startswith(f"{base}/")


async def cookie_session_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    user = await _session_owner(db, request.cookies.get(settings.cookie_name))
    if user is None:
        raise HTTPException(401, "Not authenticated")
    return user


async def optional_user(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    user = await _session_owner(db, request.cookies.get(settings.cookie_name))
    token = bearer_token(request) if user is None else None
    if token is None:
        return user
    found = await api_key_owner(db, token)
    if found is None:
        raise HTTPException(401, "Invalid API key")
    key, owner = found
    if not scope_allows(key.scope, request.url.path):
        raise HTTPException(403, f"This API key only gives access to /{key.scope}")
    return owner


async def current_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(401, "Not authenticated")
    return user
