"""Duo Studio team API: login, kanban boards, alarms, expenses and income.

Nuxt proxies /api/team/** to this app (see server/api/team/[...path].ts).
"""

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from sqlalchemy import inspect, text

from . import monitoring, notify, telegram
from .config import settings
from .db import SessionLocal, engine
from .models import Base
from .constants import API_PREFIX
from .routers import alarms, api_keys, assistant as assistant_router, auth, clients, code, cvs, events, jobs, kanban, mcp, money, monitoring as monitoring_router, push, settings as settings_router, study, time, today, work_hours

PREFIX = API_PREFIX

# Columns added after the first release: (table, column, SQL type)
ADDED_COLUMNS = [
    ("cards", "due_date", "DATE"),
    ("cards", "is_private", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("boards", "is_private", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("expenses", "recurring_id", "INTEGER REFERENCES recurring(id) ON DELETE SET NULL"),
    ("incomes", "recurring_id", "INTEGER REFERENCES recurring(id) ON DELETE SET NULL"),
    ("events", "remind", "INTEGER"),
    # Offline sync (last write wins), see sync.py
    ("alarms", "updated_at", "TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP"),
    ("events", "updated_at", "TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP"),
    ("expenses", "updated_at", "TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP"),
    ("incomes", "updated_at", "TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP"),
    # CRM links (nullable: existing rows stay as they are)
    ("cards", "client_id", "INTEGER REFERENCES clients(id) ON DELETE SET NULL"),
    ("cards", "project_id", "INTEGER REFERENCES projects(id) ON DELETE SET NULL"),
    ("events", "client_id", "INTEGER REFERENCES clients(id) ON DELETE SET NULL"),
    ("expenses", "client_id", "INTEGER REFERENCES clients(id) ON DELETE SET NULL"),
    ("expenses", "project_id", "INTEGER REFERENCES projects(id) ON DELETE SET NULL"),
    ("incomes", "client_id", "INTEGER REFERENCES clients(id) ON DELETE SET NULL"),
    ("incomes", "project_id", "INTEGER REFERENCES projects(id) ON DELETE SET NULL"),
    # Assistant chats (old messages belong to the assistant chat, see assistant.main_chat)
    ("assistant_messages", "chat_id", "INTEGER REFERENCES assistant_chats(id) ON DELETE CASCADE"),
    ("telegram_links", "current_chat", "INTEGER REFERENCES assistant_chats(id) ON DELETE SET NULL"),
    # Job search helpers (see JobShare)
    ("job_applications", "added_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),
    # Claude Code ⇄ Telegram bridge (code_bridge.py)
    ("telegram_links", "code_project", "INTEGER REFERENCES code_projects(id) ON DELETE SET NULL"),
]


def _upgrade(conn) -> None:
    """Create missing tables and add new columns to existing ones (no migrations yet)."""
    had_members = inspect(conn).has_table("board_members")
    Base.metadata.create_all(conn)
    insp = inspect(conn)
    for table, column, sql_type in ADDED_COLUMNS:
        if column not in {c["name"] for c in insp.get_columns(table)}:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
    if not had_members:
        _share_team_boards(conn)


def _share_team_boards(conn) -> None:
    """One-time switch to per-person access: a former team board stays shared
    only with people who already worked on it (created or were assigned a card)."""
    rows = conn.execute(
        text(
            "SELECT b.id, b.created_by, c.created_by, c.assignee_id FROM boards b "
            "JOIN board_columns bc ON bc.board_id = b.id JOIN cards c ON c.column_id = bc.id "
            "WHERE b.is_private = :no"
        ),
        {"no": False},
    )
    pairs = set()
    for board_id, owner, author, assignee in rows:
        for uid in (author, assignee):
            if uid is not None and uid != owner:
                pairs.add((board_id, uid))
    for board_id, uid in sorted(pairs):
        conn.execute(text("INSERT INTO board_members (board_id, user_id) VALUES (:b, :u)"), {"b": board_id, "u": uid})


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(_upgrade)
    # Notification scheduler (alarms, reminders, deadlines) when Web Push or the Telegram bot is set up
    scheduler = asyncio.create_task(notify.run_scheduler()) if notify.channels_on() else None
    # Telegram bot: notifications + assistant
    bot = asyncio.create_task(telegram.run_bot()) if telegram.configured() else None
    # Project monitoring (polls the environments set up in the panel; first project added once)
    async with SessionLocal() as db:
        await monitoring.seed(db)
    monitor = asyncio.create_task(monitoring.run_monitor())
    yield
    for task in (scheduler, bot, monitor):
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    await engine.dispose()


app = FastAPI(
    title="Duo Studio team API",
    lifespan=lifespan,
    docs_url=f"{PREFIX}/docs" if settings.docs else None,
    redoc_url=None,
    openapi_url=f"{PREFIX}/openapi.json" if settings.docs else None,
)

for r in (auth.router, kanban.router, alarms.router, money.router, events.router, settings_router.router, push.router, today.router, study.router,
          clients.router, time.router, monitoring_router.router, assistant_router.router, cvs.router, jobs.router, api_keys.router, mcp.router, work_hours.router, code.router):
    app.include_router(r, prefix=PREFIX)


@app.get(f"{PREFIX}/health", tags=["meta"])
async def health():
    return {"ok": True}
