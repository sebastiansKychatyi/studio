"""Claude Code ⇄ Telegram bridge (see code_bridge.py). Used with an API key of scope "code" by public/claude/studio-cc.py."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import code_bridge, telegram
from ..db import get_db
from ..models import User
from ..security import current_user

router = APIRouter(prefix="/code", tags=["code"])
MAX_WAIT = 25  # seconds; below the proxy read timeouts (60 s)


class MessageIn(BaseModel):
    project: str = Field(min_length=1, max_length=60)
    host: str = Field("", max_length=60)
    kind: Literal["notify", "ask", "permission"] = "notify"
    text: str = Field(min_length=1, max_length=20000)
    options: list[str] = Field(default_factory=list, max_length=code_bridge.MAX_OPTIONS)


def _out(m) -> dict:
    return {"id": m.id, "kind": m.kind, "status": m.status, "answer": m.answer}


@router.post("/messages", status_code=201)
async def post_message(body: MessageIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not telegram.configured():
        raise HTTPException(503, "The Telegram bot is not set up on this server")
    p = await code_bridge.project(db, user, body.project, body.host)
    msg = await code_bridge.post(db, user, p, body.kind, body.text, body.options, telegram.call)
    if msg is None:
        raise HTTPException(409, "Link Telegram first: panel → Settings → Telegram → Connect")
    return _out(msg)


@router.get("/messages/{message_id}")
async def get_message(message_id: int, wait: float = Query(0, ge=0, le=MAX_WAIT), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """The answer to an ask / permission; with wait, holds the request until it comes (long poll)."""

    async def answered():
        m = await code_bridge.message_of(db, user, message_id)
        return m if m is None or m.status != code_bridge.PENDING else None

    msg = await code_bridge.wait_until(db, user.id, wait, answered) or await code_bridge.message_of(db, user, message_id)
    if msg is None:
        raise HTTPException(404, "Message not found")
    return _out(msg)


@router.post("/messages/{message_id}/expire")
async def expire_message(message_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """The session stopped waiting (answered in the terminal or gave up): the Telegram buttons go away."""
    msg = await code_bridge.message_of(db, user, message_id)
    if msg is None:
        raise HTTPException(404, "Message not found")
    await code_bridge.expire(db, user, msg, telegram.call)
    return _out(msg)


@router.get("/tasks")
async def take_tasks(
    project: str = Query(min_length=1, max_length=60), host: str = Query("", max_length=60), listening: bool = False,
    wait: float = Query(0, ge=0, le=MAX_WAIT), user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
):
    """Tasks the user gave this project in Telegram (each is handed out once). listening = a running session takes them now."""
    p = await code_bridge.project(db, user, project, host, listening or None)
    tasks = await code_bridge.wait_until(db, user.id, wait, lambda: code_bridge.take_tasks(db, user, p))
    if listening:
        await code_bridge.project(db, user, project, host, True)  # seen again after the wait
    return [{"id": t.id, "text": t.text, "created_at": t.created_at} for t in tasks or []]


@router.post("/projects/{name}/leave", status_code=204)
async def leave(name: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """A listening session ended: new tasks wait for the next one."""
    await code_bridge.project(db, user, name, listening=False)
