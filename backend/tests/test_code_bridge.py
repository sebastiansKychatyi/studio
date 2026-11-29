"""Claude Code ⇄ Telegram bridge (code_bridge.py, the /code router's helpers and the bot side). Telegram is a fake."""

import asyncio
import json
import unittest
from unittest import mock

import test_assistant as base  # sets up the environment (SQLite, pywebpush stub)

from app import code_bridge, mcp_panel, telegram  # noqa: E402
from app.constants import API_KEY_SCOPE_CODE, API_KEY_SCOPE_FULL, API_KEY_SCOPE_JOBS  # noqa: E402
from app.models import CodeMessage  # noqa: E402
from app.security import scope_allows  # noqa: E402

T = code_bridge.TEXT["sk"]  # users without settings get Slovak


class BridgeTest(base.DbCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sent, self.next_mid = [], 500
        self.patch = mock.patch.object(telegram.settings, "telegram_bot_token", "123:abc")
        self.patch.start()
        telegram._username = None
        url = await telegram.link_url(self.db, self.seb.id, self.api)
        await telegram.handle_update(self.db, self.msg(f"/start {url.split('start=')[1]}"), self.api)
        self.sent.clear()

    async def asyncTearDown(self):
        self.patch.stop()
        telegram._username = None
        await super().asyncTearDown()

    def api(self, method, params):
        self.sent.append((method, params))
        if method == "getMe":
            return {"username": "duo_panel_bot"}
        self.next_mid += 1
        return {"message_id": self.next_mid}

    def texts(self):
        return [p["text"] for m, p in self.sent if m == "sendMessage"]

    def msg(self, text, reply_to=None):
        m = {"chat": {"id": 555, "type": "private"}, "from": {"id": 555, "language_code": "en"}, "text": text}
        if reply_to:
            m["reply_to_message"] = {"message_id": reply_to}
        return {"update_id": 1, "message": m}

    def press(self, data):
        return {"update_id": 2, "callback_query": {"id": "q", "data": data, "message": {"message_id": 1, "chat": {"id": 555}}}}

    async def post(self, kind="notify", text="Done", options=(), name="studio"):
        p = await code_bridge.project(self.db, self.seb, name, "laptop")
        return await code_bridge.post(self.db, self.seb, p, kind, text, list(options), self.api)

    async def test_notify_goes_to_the_linked_chat_with_project_and_host(self):
        msg = await self.post(text="Built <ok>")
        method, params = self.sent[-1]
        self.assertEqual((method, params["chat_id"]), ("sendMessage", 555))
        self.assertIn("<b>studio</b> · laptop", params["text"])
        self.assertIn("Built &lt;ok&gt;", params["text"])
        self.assertEqual((msg.status, msg.tg_message_id), ("delivered", self.next_mid))

    async def test_nothing_is_sent_without_telegram(self):
        p = await code_bridge.project(self.db, self.roman, "x")
        self.assertIsNone(await code_bridge.post(self.db, self.roman, p, "notify", "hi", [], self.api))

    async def test_ask_answered_with_a_button(self):
        msg = await self.post("ask", "Which DB?", ["Postgres", "SQLite"])
        self.assertIn("callback_data", json.dumps(self.sent[-1][1]["reply_markup"]))
        await telegram.handle_update(self.db, self.press(f"k:{msg.id}:1"), self.api)
        await self.db.refresh(msg)
        self.assertEqual((msg.status, msg.answer), ("answered", "SQLite"))
        # A second press is too late
        await telegram.handle_update(self.db, self.press(f"k:{msg.id}:0"), self.api)
        await self.db.refresh(msg)
        self.assertEqual(msg.answer, "SQLite")
        self.assertEqual(self.sent[-1][1]["text"], T["late"])

    async def test_ask_answered_with_a_reply_and_the_long_poll_wakes(self):
        msg = await self.post("ask", "Name of the branch?")

        async def check():
            m = await code_bridge.message_of(self.db, self.seb, msg.id)
            return m if m.status != "pending" else None

        waiting = asyncio.create_task(code_bridge.wait_until(self.db, self.seb.id, 10, check))
        await asyncio.sleep(0.05)
        async with self.Session() as other:
            await telegram.handle_update(other, self.msg("feature/tg", reply_to=msg.tg_message_id), self.api)
        got = await asyncio.wait_for(waiting, 3)
        self.assertEqual(got.answer, "feature/tg")
        self.assertEqual(T["answered"].format(name="studio"), self.texts()[-1])

    async def test_permission_buttons_and_text_reply(self):
        msg = await self.post("permission", "Bash: rm -rf build")
        await telegram.handle_update(self.db, self.press(f"k:{msg.id}:y"), self.api)
        await self.db.refresh(msg)
        self.assertEqual(msg.answer, "allow")
        other = await self.post("permission", "Bash: git push")
        await telegram.handle_update(self.db, self.msg("nope", reply_to=other.tg_message_id), self.api)
        await self.db.refresh(other)
        self.assertEqual(other.answer, "deny")

    async def test_reply_to_a_notification_is_a_task_handed_out_once(self):
        msg = await self.post(text="Finished")
        with mock.patch.object(base.assistant, "handle") as handle:
            await telegram.handle_update(self.db, self.msg("now add tests", reply_to=msg.tg_message_id), self.api)
        handle.assert_not_called()
        self.assertEqual(T["queued"].format(name="studio"), self.texts()[-1])  # nobody listening yet
        p = await code_bridge.project(self.db, self.seb, "Studio")  # names ignore case
        self.assertEqual([t.text for t in await code_bridge.take_tasks(self.db, self.seb, p)], ["now add tests"])
        self.assertEqual(await code_bridge.take_tasks(self.db, self.seb, p), [])

    async def test_choose_a_project_then_plain_text_are_tasks_until_assistant(self):
        await code_bridge.project(self.db, self.seb, "edrivebook", listening=True)
        p = await code_bridge.project(self.db, self.seb, "studio")
        await telegram.handle_update(self.db, self.msg("/projects"), self.api)
        buttons = json.dumps(self.sent[-1][1]["reply_markup"], ensure_ascii=False)
        self.assertIn("🟢 edrivebook", buttons)
        await telegram.handle_update(self.db, self.press(f"k:p:{p.id}"), self.api)
        with mock.patch.object(base.assistant, "handle") as handle:
            await telegram.handle_update(self.db, self.msg("fix the footer"), self.api)
            handle.assert_not_called()
            await telegram.handle_update(self.db, self.msg("/assistant"), self.api)
        rows = (await self.db.scalars(code_bridge.select(CodeMessage).where(CodeMessage.kind == "task"))).all()
        self.assertEqual([(r.project_id, r.text) for r in rows], [(p.id, "fix the footer")])
        from app.models import TelegramLink

        link = await self.db.get(TelegramLink, self.seb.id)
        await self.db.refresh(link)
        self.assertIsNone(link.code_project)

    async def test_task_command_finds_the_project_by_prefix(self):
        e = await code_bridge.project(self.db, self.seb, "edrivebook", listening=True)
        await telegram.handle_update(self.db, self.msg("/task edri deploy the demo"), self.api)
        self.assertEqual(T["sent"].format(name="edrivebook"), self.texts()[-1])
        self.assertEqual([t.text for t in await code_bridge.take_tasks(self.db, self.seb, e)], ["deploy the demo"])
        await telegram.handle_update(self.db, self.msg("/task nope x"), self.api)
        self.assertEqual(T["noProject"].format(name="nope"), self.texts()[-1])

    async def test_projects_of_other_users_cannot_be_chosen(self):
        theirs = await code_bridge.project(self.db, self.roman, "secret")
        await telegram.handle_update(self.db, self.press(f"k:p:{theirs.id}"), self.api)
        with mock.patch.object(base.assistant, "handle") as handle:
            handle.return_value = mock.Mock(text="ok", id=1, actions="[]")
            await telegram.handle_update(self.db, self.msg("hello"), self.api)
        self.assertEqual(await code_bridge.take_tasks(self.db, self.roman, theirs), [])

    async def test_not_understood_text_is_offered_to_recent_projects(self):
        from app.models import AssistantMessage

        p = await code_bridge.project(self.db, self.seb, "studio")
        chat = await base.assistant.main_chat(self.db, self.seb.id)
        noclaude = base.assistant.TEXT["sk"]["noClaude"]

        async def fake_handle(db, user, text, via, chat=None, **kw):
            db.add(AssistantMessage(user_id=user.id, chat_id=chat.id, role="user", via=via, text=text))
            reply = AssistantMessage(user_id=user.id, chat_id=chat.id, role="assistant", via=via, text=noclaude)
            db.add(reply)
            await db.commit()
            return reply

        with mock.patch.object(base.assistant, "handle", side_effect=fake_handle):
            await telegram.handle_update(self.db, self.msg("запушь на гитхаб"), self.api)
        self.assertEqual(self.texts()[-1], T["forward"])
        data = self.sent[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.assertTrue(data.startswith("kf:") and data.endswith(f":{p.id}"))
        await telegram.handle_update(self.db, self.press(data), self.api)
        self.assertEqual([t.text for t in await code_bridge.take_tasks(self.db, self.seb, p)], ["запушь на гитхаб"])
        self.assertIsNotNone(chat)

    async def test_not_understood_without_projects_keeps_the_answer(self):
        from app.models import AssistantMessage

        noclaude = base.assistant.TEXT["sk"]["noClaude"]

        async def fake_handle(db, user, text, via, chat=None, **kw):
            reply = AssistantMessage(user_id=user.id, chat_id=chat.id, role="assistant", via=via, text=noclaude)
            db.add(reply)
            await db.commit()
            return reply

        with mock.patch.object(base.assistant, "handle", side_effect=fake_handle):
            await telegram.handle_update(self.db, self.msg("blabla"), self.api)
        self.assertEqual(self.texts()[-1], noclaude)


class ScopeTest(unittest.TestCase):
    def test_code_keys_only_reach_the_bridge(self):
        self.assertTrue(scope_allows(API_KEY_SCOPE_CODE, "/api/team/code/messages"))
        self.assertFalse(scope_allows(API_KEY_SCOPE_CODE, "/api/team/expenses"))
        self.assertFalse(scope_allows(API_KEY_SCOPE_CODE, "/api/team/jobs"))
        self.assertFalse(scope_allows(API_KEY_SCOPE_JOBS, "/api/team/code/tasks"))
        self.assertTrue(scope_allows(API_KEY_SCOPE_FULL, "/api/team/code/tasks"))
        self.assertEqual(mcp_panel.tools_for_api_key(API_KEY_SCOPE_CODE), frozenset())


if __name__ == "__main__":
    unittest.main()
