"""Claude Code ⇄ Telegram bridge.

Claude Code sessions on the user's computers (public/claude/studio-cc.py with an API key of scope "code") post
messages here: notify ("done"), ask (a question that waits for an answer) and permission (allow / deny a tool).
They are sent to the user's linked Telegram chat; an answer comes back as a button press or a Telegram reply.
The other way, the user gives tasks to a project from Telegram (/projects, /task, or a reply to a message of the
project); a session of that project takes them from /code/tasks (pushed into a running session through a channel,
or handed over when Claude stops). Projects appear by themselves the first time a session of them makes contact.
"""

import asyncio
import html
import json
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AssistantMessage, CodeMessage, CodeProject, TelegramLink, User
from .sync import as_utc, utcnow

KINDS_OUT = ("notify", "ask", "permission")
TASK = "task"
PENDING, ANSWERED, DELIVERED, EXPIRED = "pending", "answered", "delivered", "expired"
LIVE = timedelta(minutes=2)  # a listening session asks for tasks at least every ~30 s
MAX_OPTIONS = 8
PROJECTS_SHOWN = 20
FORWARD_TO = 3  # recent projects offered when the assistant did not understand a message

TEXT = {
    "sk": {
        "projects": "Claude Code projekty (vyber, kam posielať úlohy):", "none": "Zatiaľ žiadne projekty. Spusti Claude Code s mostom (Nastavenia → API kľúče → Claude Code ⇄ Telegram).",
        "now": "Teraz píšeš úlohy do projektu {name}. Každá správa = úloha pre Claude. /assistant — späť.",
        "sent": "📨 Úloha poslaná do {name}.", "queued": "📥 Úloha čaká v {name} — Claude ju dostane, keď sa tam spustí alebo dokončí prácu.",
        "answered": "✅ Odpoveď poslaná do {name}.", "allow": "✅ Povoliť", "deny": "✖ Zamietnuť", "allowed": "Povolené", "denied": "Zamietnuté",
        "asks": "pýta sa", "wants": "chce spustiť", "replyHint": "Odpovedz na túto správu (Reply) alebo stlač tlačidlo.",
        "forward": "Asistent tomu nerozumel. Poslať to ako úlohu pre Claude Code?", "taskUsage": "Použitie: /task projekt text úlohy", "noProject": "Projekt {name} nepoznám. /projects — zoznam.", "late": "Už neplatí",
        "help": "/projects — Claude Code projekty · /task projekt text — úloha · Reply na správu Claude — odpoveď alebo nová úloha.",
    },
    "cs": {
        "projects": "Claude Code projekty (vyber, kam posílat úkoly):", "none": "Zatím žádné projekty. Spusť Claude Code s mostem (Nastavení → API klíče → Claude Code ⇄ Telegram).",
        "now": "Teď píšeš úkoly do projektu {name}. Každá zpráva = úkol pro Claude. /assistant — zpět.",
        "sent": "📨 Úkol poslán do {name}.", "queued": "📥 Úkol čeká v {name} — Claude ho dostane, až se tam spustí nebo dokončí práci.",
        "answered": "✅ Odpověď poslána do {name}.", "allow": "✅ Povolit", "deny": "✖ Zamítnout", "allowed": "Povoleno", "denied": "Zamítnuto",
        "asks": "se ptá", "wants": "chce spustit", "replyHint": "Odpověz na tuto zprávu (Reply) nebo stiskni tlačítko.",
        "forward": "Asistent tomu nerozuměl. Poslat to jako úkol pro Claude Code?", "taskUsage": "Použití: /task projekt text úkolu", "noProject": "Projekt {name} neznám. /projects — seznam.", "late": "Už neplatí",
        "help": "/projects — Claude Code projekty · /task projekt text — úkol · Reply na zprávu Claude — odpověď nebo nový úkol.",
    },
    "uk": {
        "projects": "Проєкти Claude Code (вибери, куди слати завдання):", "none": "Поки немає проєктів. Запусти Claude Code з мостом (Налаштування → API-ключі → Claude Code ⇄ Telegram).",
        "now": "Тепер пишеш завдання в проєкт {name}. Кожне повідомлення = завдання для Claude. /assistant — назад.",
        "sent": "📨 Завдання надіслано в {name}.", "queued": "📥 Завдання чекає в {name} — Claude отримає його, коли там запуститься або закінчить роботу.",
        "answered": "✅ Відповідь надіслано в {name}.", "allow": "✅ Дозволити", "deny": "✖ Відхилити", "allowed": "Дозволено", "denied": "Відхилено",
        "asks": "питає", "wants": "хоче виконати", "replyHint": "Дай відповідь на це повідомлення (Reply) або натисни кнопку.",
        "forward": "Асистент не зрозумів. Надіслати це як завдання для Claude Code?", "taskUsage": "Як: /task проєкт текст завдання", "noProject": "Проєкт {name} не знайдено. /projects — список.", "late": "Вже неактуально",
        "help": "/projects — проєкти Claude Code · /task проєкт текст — завдання · Reply на повідомлення Claude — відповідь або нове завдання.",
    },
    "en": {
        "projects": "Claude Code projects (pick where tasks go):", "none": "No projects yet. Start Claude Code with the bridge (Settings → API keys → Claude Code ⇄ Telegram).",
        "now": "Now writing tasks to project {name}. Every message = a task for Claude. /assistant — back.",
        "sent": "📨 Task sent to {name}.", "queued": "📥 Task waits in {name} — Claude gets it when a session starts there or finishes its work.",
        "answered": "✅ Answer sent to {name}.", "allow": "✅ Allow", "deny": "✖ Deny", "allowed": "Allowed", "denied": "Denied",
        "asks": "asks", "wants": "wants to run", "replyHint": "Reply to this message or press a button.",
        "forward": "The assistant did not get that. Send it to Claude Code as a task?", "taskUsage": "Usage: /task project task text", "noProject": "No project {name}. /projects — the list.", "late": "No longer valid",
        "help": "/projects — Claude Code projects · /task project text — a task · Reply to a Claude message — an answer or a new task.",
    },
}

# Woken when something arrives for a user, so long polls answer at once (one API process)
_wake: dict[int, asyncio.Event] = {}


def _event(user_id: int) -> asyncio.Event:
    return _wake.setdefault(user_id, asyncio.Event())


def wake(user_id: int) -> None:
    _event(user_id).set()


async def wait_until(db: AsyncSession, user_id: int, wait: float, check):
    """Run check() until it returns something truthy or wait seconds pass (long poll)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + max(0.0, wait)
    while True:
        found = await check()  # its queries use populate_existing to see other sessions' commits
        left = end - loop.time()
        if found or left <= 0:
            return found
        event = _event(user_id)
        event.clear()
        try:
            await asyncio.wait_for(event.wait(), timeout=min(left, 2.0))  # also re-check now and then
        except TimeoutError:
            pass


def _name(name: str) -> str:
    return " ".join(name.split())[:60] or "project"


async def project(db: AsyncSession, user: User, name: str, host: str = "", listening: bool | None = None) -> CodeProject:
    """The user's project by name (created on first contact); marks it as just seen."""
    name = _name(name)
    row = await db.scalar(select(CodeProject).where(CodeProject.user_id == user.id, func.lower(CodeProject.name) == name.lower()))
    if row is None:
        row = CodeProject(user_id=user.id, name=name)
        db.add(row)
    row.seen_at = utcnow()
    if host:
        row.host = host[:60]
    if listening is not None:
        row.listening = listening
    await db.commit()
    return row


def is_listening(p: CodeProject) -> bool:
    return p.listening and utcnow() - as_utc(p.seen_at) < LIVE


async def _lang(db: AsyncSession, user: User) -> str:
    from .telegram import _lang

    return await _lang(db, user, None)


# ===== From Claude Code =====
def _head(p: CodeProject) -> str:
    host = f" · {html.escape(p.host)}" if p.host else ""
    return f"<b>{html.escape(p.name)}</b>{host}"


async def post(db: AsyncSession, user: User, p: CodeProject, kind: str, text: str, options: list[str], api) -> CodeMessage | None:
    """Send a message of Claude Code to the user's Telegram; None when Telegram is not linked."""
    from . import telegram

    chat_id = await telegram.chat_of(db, user.id)
    if chat_id is None:
        return None
    t = TEXT[await _lang(db, user)]
    options = [o.strip()[:60] for o in options if o and o.strip()][:MAX_OPTIONS]
    msg = CodeMessage(user_id=user.id, project_id=p.id, kind=kind, text=text, options=json.dumps(options, ensure_ascii=False),
                      status=PENDING if kind in ("ask", "permission") else DELIVERED)
    db.add(msg)
    await db.commit()
    body = html.escape(text[: telegram.LIMIT - 300])
    if kind == "ask":
        content = f"❓ {_head(p)} {t['asks']}:\n{body}\n\n<i>{t['replyHint']}</i>"
        rows = [[{"text": o, "callback_data": f"k:{msg.id}:{i}"}] for i, o in enumerate(options)]
    elif kind == "permission":
        content = f"🔐 {_head(p)} {t['wants']}:\n{body}"
        rows = [[{"text": t["allow"], "callback_data": f"k:{msg.id}:y"}, {"text": t["deny"], "callback_data": f"k:{msg.id}:n"}]]
    else:
        content, rows = f"🤖 {_head(p)}\n{body}", []
    params = {"chat_id": chat_id, "text": content, "parse_mode": "HTML", "disable_web_page_preview": True}
    if markup := telegram.keyboard(rows):
        params["reply_markup"] = markup
    sent = await asyncio.to_thread(api, "sendMessage", params)
    msg.tg_message_id = (sent or {}).get("message_id")
    await db.commit()
    return msg


async def message_of(db: AsyncSession, user: User, message_id: int) -> CodeMessage | None:
    msg = await db.get(CodeMessage, message_id, populate_existing=True)
    return msg if msg is not None and msg.user_id == user.id else None


async def expire(db: AsyncSession, user: User, msg: CodeMessage, api) -> None:
    """The session no longer waits (answered in the terminal, timed out): drop the buttons."""
    if msg.status != PENDING:
        return
    msg.status = EXPIRED
    await db.commit()
    await _drop_buttons(db, user, msg, api)


async def _drop_buttons(db: AsyncSession, user: User, msg: CodeMessage, api) -> None:
    from . import telegram

    chat_id = await telegram.chat_of(db, user.id)
    if chat_id and msg.tg_message_id:
        await asyncio.to_thread(api, "editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg.tg_message_id, "reply_markup": {"inline_keyboard": []}})


async def take_tasks(db: AsyncSession, user: User, p: CodeProject) -> list[CodeMessage]:
    """Pending tasks of the project, oldest first; they count as delivered from now on."""
    rows = (await db.scalars(select(CodeMessage).where(CodeMessage.project_id == p.id, CodeMessage.kind == TASK, CodeMessage.status == PENDING)
                             .order_by(CodeMessage.id).execution_options(populate_existing=True))).all()
    for r in rows:
        r.status = DELIVERED
    if rows:
        await db.commit()
    return list(rows)


# ===== From Telegram =====
async def _send(chat_id: int, text: str, api, markup: dict | None = None) -> None:
    from . import telegram

    await telegram.send(chat_id, text, markup, api)


async def _answer(db: AsyncSession, user: User, msg: CodeMessage, answer: str) -> bool:
    if msg.status != PENDING:
        return False
    msg.status, msg.answer, msg.answered_at = ANSWERED, answer, utcnow()
    await db.commit()
    wake(user.id)
    return True


async def add_task(db: AsyncSession, user: User, p: CodeProject, text: str, chat_id: int, api) -> CodeMessage:
    t = TEXT[await _lang(db, user)]
    msg = CodeMessage(user_id=user.id, project_id=p.id, kind=TASK, text=text, status=PENDING)
    db.add(msg)
    await db.commit()
    wake(user.id)
    await _send(chat_id, t["sent" if is_listening(p) else "queued"].format(name=html.escape(p.name)), api)
    return msg


async def _projects(db: AsyncSession, user: User) -> list[CodeProject]:
    return list((await db.scalars(select(CodeProject).where(CodeProject.user_id == user.id).order_by(CodeProject.seen_at.desc()))).all())


async def _by_name(db: AsyncSession, user: User, name: str) -> CodeProject | None:
    name = name.lower()
    rows = await _projects(db, user)
    return next((p for p in rows if p.name.lower() == name), None) or next((p for p in rows if p.name.lower().startswith(name)), None)


async def on_reply(db: AsyncSession, user: User, chat_id: int, reply_to: int, text: str, api) -> bool:
    """A Telegram reply to a message of Claude Code: the answer to its question, otherwise a new task."""
    msg = await db.scalar(select(CodeMessage).where(CodeMessage.user_id == user.id, CodeMessage.tg_message_id == reply_to).order_by(CodeMessage.id.desc()))
    if msg is None:
        return False
    p = await db.get(CodeProject, msg.project_id)
    t = TEXT[await _lang(db, user)]
    if msg.kind in ("ask", "permission") and msg.status == PENDING:
        answer = text
        if msg.kind == "permission":
            answer = "allow" if text.strip().lower().rstrip("!.") in ("y", "yes", "ok", "allow", "да", "так", "ano", "áno", "+") else "deny"
        await _answer(db, user, msg, answer)
        await _drop_buttons(db, user, msg, api)
        await _send(chat_id, t["answered"].format(name=html.escape(p.name)), api)
    else:
        await add_task(db, user, p, text, chat_id, api)
    return True


async def on_text(db: AsyncSession, user: User, chat_id: int, text: str, api) -> bool:
    """/projects, /task and plain text while a project is chosen; False = not for the bridge."""
    t = TEXT[await _lang(db, user)]
    if text in ("/projects", "/code"):
        await list_projects(db, user, chat_id, api)
        return True
    if text == "/task" or text.startswith("/task "):
        name, _, task = text[6:].strip().partition(" ")
        if not name or not task.strip():
            await _send(chat_id, t["taskUsage"], api)
            return True
        p = await _by_name(db, user, name)
        if p is None:
            await _send(chat_id, t["noProject"].format(name=html.escape(name)), api)
        else:
            await add_task(db, user, p, task.strip(), chat_id, api)
        return True
    if text.startswith("/"):
        return False
    link = await db.get(TelegramLink, user.id)
    p = await db.get(CodeProject, link.code_project) if link and link.code_project else None
    if p is None:
        return False
    await add_task(db, user, p, text, chat_id, api)
    return True


async def list_projects(db: AsyncSession, user: User, chat_id: int, api) -> None:
    from . import telegram

    t = TEXT[await _lang(db, user)]
    rows = await _projects(db, user)
    if not rows:
        await _send(chat_id, t["none"], api)
        return
    link = await db.get(TelegramLink, user.id)
    current = link.code_project if link else None
    buttons = []
    for p in rows[:PROJECTS_SHOWN]:
        dot = "🟢" if is_listening(p) else ("🟡" if utcnow() - as_utc(p.seen_at) < LIVE else "⚪")
        buttons.append([{"text": f"{'• ' if p.id == current else ''}{dot} {p.name}"[:60], "callback_data": f"k:p:{p.id}"}])
    buttons.append([{"text": telegram.TEXT[await _lang(db, user)]["assistant"], "callback_data": "k:p:0"}])
    await _send(chat_id, t["projects"], api, telegram.keyboard(buttons))


async def choose(db: AsyncSession, user: User, project_id: int | None) -> CodeProject | None:
    link = await db.get(TelegramLink, user.id)
    p = await db.get(CodeProject, project_id) if project_id else None
    if p is not None and p.user_id != user.id:
        p = None
    if link is not None:
        link.code_project = p.id if p else None
        await db.commit()
    return p


async def on_callback(db: AsyncSession, user: User, chat_id: int, parts: list[str], api) -> str:
    """Buttons k:p:<project> (choose where tasks go) and k:<message>:<option | y | n>. Returns the toast text."""
    from . import telegram

    t = TEXT[await _lang(db, user)]
    if len(parts) != 3:
        return ""
    if parts[1] == "p" and parts[2].isdigit():
        p = await choose(db, user, int(parts[2]))
        tg = telegram.TEXT[await _lang(db, user)]
        if p is None:
            await telegram._switch(db, user, None)
            note = tg["now"].format(title=tg["assistant"])
        else:
            note = t["now"].format(name=p.name)
        await _send(chat_id, html.escape(note), api)
        return note
    if not parts[1].isdigit():
        return ""
    msg = await message_of(db, user, int(parts[1]))
    if msg is None:
        return ""
    if msg.kind == "permission" and parts[2] in ("y", "n"):
        answer, note = ("allow", t["allowed"]) if parts[2] == "y" else ("deny", t["denied"])
    elif msg.kind == "ask" and parts[2].isdigit() and int(parts[2]) < len(options := json.loads(msg.options)):
        answer = note = options[int(parts[2])]
    else:
        return ""
    if not await _answer(db, user, msg, answer):
        note = t["late"]
    await _drop_buttons(db, user, msg, api)
    return note


async def offer_forward(db: AsyncSession, user: User, chat_id: int, answer_id: int, api) -> bool:
    """The assistant did not understand a message: offer it to the recent Claude Code projects instead. False = none."""
    from . import telegram

    asked = await db.scalar(select(AssistantMessage).where(AssistantMessage.user_id == user.id, AssistantMessage.role == "user", AssistantMessage.id < answer_id)
                            .order_by(AssistantMessage.id.desc()))
    projects = (await _projects(db, user))[:FORWARD_TO]
    if asked is None or not projects:
        return False
    t = TEXT[await _lang(db, user)]
    rows = [[{"text": f"🤖 → {p.name}"[:60], "callback_data": f"kf:{asked.id}:{p.id}"}] for p in projects]
    await _send(chat_id, t["forward"], api, telegram.keyboard(rows))
    return True


async def forward(db: AsyncSession, user: User, chat_id: int, message_id: int, asked_id: int, project_id: int, api) -> str:
    """Button of offer_forward: the message becomes a task of that project (once)."""
    asked, p = await db.get(AssistantMessage, asked_id), await db.get(CodeProject, project_id)
    if asked is None or p is None or asked.user_id != user.id or p.user_id != user.id:
        return ""
    await asyncio.to_thread(api, "editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
    await add_task(db, user, p, asked.text, chat_id, api)
    return p.name
