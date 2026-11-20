import importlib.util
import json
import os
import sys
import types
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
if importlib.util.find_spec("pywebpush") is None:
    stub = types.ModuleType("pywebpush")
    stub.WebPushException, stub.webpush = Exception, lambda *a, **k: None
    sys.modules["pywebpush"] = stub

from app import mcp_panel  # noqa: E402
from app.constants import API_KEY_SCOPE_FULL, API_KEY_SCOPE_JOBS, API_PREFIX  # noqa: E402
from app.jobs import company_key, url_key  # noqa: E402

HAS_DB_DEPS = all(importlib.util.find_spec(name) for name in ("aiosqlite", "httpx"))


class CompanyKeyTest(unittest.TestCase):
    def test_same_company_written_differently(self):
        self.assertEqual(company_key("Acme s.r.o."), company_key("ACME"))
        self.assertEqual(company_key("Globex GmbH"), "globex")
        self.assertEqual(company_key("Škoda Auto a.s."), "skoda auto")
        self.assertEqual(company_key("Initech Co., Ltd."), "initech")
        self.assertEqual(company_key("ТОВ Ромашка"), "ромашка")
        self.assertEqual(company_key("Hooli Sp. z o.o."), "hooli")

    def test_short_names_are_kept(self):
        self.assertEqual(company_key("Project S"), "project s")
        self.assertEqual(company_key("AS"), "as")

    def test_url_key(self):
        self.assertEqual(url_key("https://www.linkedin.com/jobs/view/123/"), url_key("linkedin.com/jobs/view/123"))
        self.assertNotEqual(url_key("https://djinni.co/jobs/1"), url_key("https://djinni.co/jobs/2"))
        self.assertEqual(url_key("  "), "")


class ToolScopeTest(unittest.TestCase):
    def test_jobs_key_sees_only_job_tools(self):
        self.assertEqual(mcp_panel.tools_for_api_key(API_KEY_SCOPE_JOBS), mcp_panel.JOB_TOOLS)

    def test_full_key_has_no_confirm_tool(self):
        tools = mcp_panel.tools_for_api_key(API_KEY_SCOPE_FULL)
        self.assertIn("update_job", tools)
        self.assertIn("add_expense", tools)
        self.assertNotIn("propose_change", tools)

    def test_assistant_cannot_change_jobs_directly(self):
        names = {t["name"] for t in mcp_panel.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
        self.assertTrue({"list_jobs", "check_job", "add_job"} <= names)
        self.assertNotIn("update_job", names)
        refused = mcp_panel.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "update_job", "arguments": {"job_id": 1}}})
        self.assertIn("error", refused)

    def test_api_key_goes_in_the_authorization_header(self):
        token = mcp_panel.RUN.set({"PANEL_API": "http://api", "PANEL_KEY": "duo_abc", "actions": []})
        try:
            headers = mcp_panel.auth_headers()
        finally:
            mcp_panel.RUN.reset(token)
        self.assertEqual(headers["Authorization"], "Bearer duo_abc")
        self.assertNotIn("Cookie", headers)

    def test_add_job_is_marked_as_claude(self):
        token = mcp_panel.RUN.set({"PANEL_API": "http://api", "PANEL_KEY": "duo_abc", "actions": [], "tools": mcp_panel.JOB_TOOLS})
        try:
            with mock.patch.object(mcp_panel, "api", return_value={"id": 9}) as api:
                mcp_panel.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": "add_job", "arguments": {"company": "Acme", "position": "Backend dev", "via": "panel"}}})
        finally:
            mcp_panel.RUN.reset(token)
        self.assertEqual(api.call_args.args[:2], ("POST", "/jobs"))
        self.assertEqual(api.call_args.args[2]["via"], "claude")


@unittest.skipUnless(HAS_DB_DEPS, "needs aiosqlite and httpx")
class ApiCase(unittest.IsolatedAsyncioTestCase):
    ROUTER_NAMES = ("cvs", "jobs", "api_keys", "clients", "mcp")

    async def asyncSetUp(self):
        import httpx
        from fastapi import FastAPI
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlalchemy.pool import StaticPool

        from app.config import settings
        from app.db import get_db
        from app.models import Base, Session, User
        from app.security import _now, _sha

        self.engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async def test_db():
            async with session_factory() as db:
                yield db

        app = FastAPI()
        for name in self.ROUTER_NAMES:
            app.include_router(importlib.import_module(f"app.routers.{name}").router, prefix=API_PREFIX)
        app.dependency_overrides[get_db] = test_db

        async with session_factory() as db:
            self.roman, self.seb = User(username="roman", password_hash="x"), User(username="seb", password_hash="x")
            db.add_all([self.roman, self.seb])
            await db.flush()
            db.add_all([
                Session(token_hash=_sha("roman-cookie"), user_id=self.roman.id, expires_at=_now() + timedelta(days=1)),
                Session(token_hash=_sha("seb-cookie"), user_id=self.seb.id, expires_at=_now() + timedelta(days=1)),
            ])
            await db.commit()

        transport = httpx.ASGITransport(app=app)
        self.cookie_name = settings.cookie_name
        self.http = httpx.AsyncClient(transport=transport, base_url="http://test")

    async def asyncTearDown(self):
        await self.http.aclose()
        await self.engine.dispose()

    def as_user(self, who: str) -> dict:
        return {"Cookie": f"{self.cookie_name}={who}-cookie"}

    def with_key(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    async def new_key(self, scope: str, who: str = "roman") -> str:
        r = await self.http.post(f"{API_PREFIX}/api-keys", json={"name": "Claude", "scope": scope}, headers=self.as_user(who))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["token"]

    async def add_job(self, headers: dict, **fields) -> "httpx.Response":
        return await self.http.post(f"{API_PREFIX}/jobs", json={"position": "Backend developer", "company": "Acme", **fields}, headers=headers)


class ApiKeyTest(ApiCase):
    async def test_key_is_shown_once_and_stored_hashed(self):
        token = await self.new_key(API_KEY_SCOPE_JOBS)
        self.assertTrue(token.startswith("duo_"))
        listed = (await self.http.get(f"{API_PREFIX}/api-keys", headers=self.as_user("roman"))).json()
        self.assertEqual(len(listed), 1)
        self.assertNotIn("token", listed[0])
        self.assertTrue(token.startswith(listed[0]["hint"]))

    async def test_key_cannot_manage_keys(self):
        token = await self.new_key(API_KEY_SCOPE_FULL)
        r = await self.http.post(f"{API_PREFIX}/api-keys", json={"name": "x", "scope": "full"}, headers=self.with_key(token))
        self.assertEqual(r.status_code, 401)

    async def test_jobs_key_reaches_only_jobs(self):
        token = await self.new_key(API_KEY_SCOPE_JOBS)
        self.assertEqual((await self.add_job(self.with_key(token))).status_code, 201)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/clients", headers=self.with_key(token))).status_code, 403)

    async def test_full_key_reaches_the_rest(self):
        token = await self.new_key(API_KEY_SCOPE_FULL)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/clients", headers=self.with_key(token))).status_code, 200)

    async def test_wrong_and_deleted_keys_are_refused(self):
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs", headers=self.with_key("duo_nope"))).status_code, 401)
        token = await self.new_key(API_KEY_SCOPE_JOBS)
        key_id = (await self.http.get(f"{API_PREFIX}/api-keys", headers=self.as_user("roman"))).json()[0]["id"]
        self.assertEqual((await self.http.delete(f"{API_PREFIX}/api-keys/{key_id}", headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.delete(f"{API_PREFIX}/api-keys/{key_id}", headers=self.as_user("roman"))).status_code, 204)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs", headers=self.with_key(token))).status_code, 401)

    async def test_key_acts_as_its_owner(self):
        token = await self.new_key(API_KEY_SCOPE_JOBS, who="seb")
        await self.add_job(self.with_key(token))
        self.assertEqual(len((await self.http.get(f"{API_PREFIX}/jobs", headers=self.as_user("seb"))).json()), 1)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs", headers=self.as_user("roman"))).json(), [])


class JobsTest(ApiCase):
    async def test_same_company_is_refused_with_the_match(self):
        await self.add_job(self.as_user("roman"), company="Acme s.r.o.", status="applied")
        r = await self.add_job(self.as_user("roman"), company="ACME", position="Frontend developer")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["matches"][0]["company"], "Acme s.r.o.")
        self.assertEqual((await self.add_job(self.as_user("roman"), company="ACME", allow_duplicate=True)).status_code, 201)

    async def test_same_vacancy_link_is_refused(self):
        await self.add_job(self.as_user("roman"), company="Globex", url="https://www.linkedin.com/jobs/view/1/")
        r = await self.add_job(self.as_user("roman"), company="Globex Corporation Europe", url="linkedin.com/jobs/view/1")
        self.assertEqual(r.status_code, 409)

    async def test_check_before_applying(self):
        await self.add_job(self.as_user("roman"), company="Initech GmbH")
        hit = (await self.http.get(f"{API_PREFIX}/jobs/check", params={"company": "initech"}, headers=self.as_user("roman"))).json()
        miss = (await self.http.get(f"{API_PREFIX}/jobs/check", params={"company": "Hooli"}, headers=self.as_user("roman"))).json()
        other_user = (await self.http.get(f"{API_PREFIX}/jobs/check", params={"company": "initech"}, headers=self.as_user("seb"))).json()
        self.assertEqual(len(hit["matches"]), 1)
        self.assertEqual(miss["matches"], [])
        self.assertEqual(other_user["matches"], [])

    async def test_applied_date_follows_the_status(self):
        found = (await self.add_job(self.as_user("roman"), status="found")).json()
        self.assertIsNone(found["applied_on"])
        applied = (await self.http.patch(f"{API_PREFIX}/jobs/{found['id']}", json={"status": "applied"}, headers=self.as_user("roman"))).json()
        self.assertIsNotNone(applied["applied_on"])
        direct = (await self.add_job(self.as_user("roman"), company="Hooli")).json()
        self.assertIsNotNone(direct["applied_on"])

    async def test_other_people_cannot_touch_my_jobs(self):
        job = (await self.add_job(self.as_user("roman"))).json()
        self.assertEqual((await self.http.patch(f"{API_PREFIX}/jobs/{job['id']}", json={"status": "offer"}, headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.delete(f"{API_PREFIX}/jobs/{job['id']}", headers=self.as_user("seb"))).status_code, 404)

    async def test_salary_can_be_cleared(self):
        job = (await self.add_job(self.as_user("roman"), salary_min=3000, salary_max=4000, currency="EUR")).json()
        r = await self.http.patch(f"{API_PREFIX}/jobs/{job['id']}", json={"salary_min": None}, headers=self.as_user("roman"))
        self.assertIsNone(r.json()["salary_min"])
        self.assertEqual(r.json()["salary_max"], 4000)


class CvTest(ApiCase):
    PDF = b"%PDF-1.4 fake cv"

    async def upload(self, headers: dict, filename: str = "Roman CV.pdf", data: bytes = PDF, name: str = "") -> "httpx.Response":
        return await self.http.post(f"{API_PREFIX}/jobs/cvs", params={"filename": filename, "name": name}, content=data, headers=headers)

    async def test_upload_and_download(self):
        cv = (await self.upload(self.as_user("roman"))).json()
        self.assertEqual((cv["name"], cv["filename"], cv["size"], cv["sent"]), ("Roman CV", "Roman CV.pdf", len(self.PDF), 0))
        r = await self.http.get(f"{API_PREFIX}/jobs/cvs/{cv['id']}/file", headers=self.as_user("roman"))
        self.assertEqual((r.status_code, r.content, r.headers["content-type"]), (200, self.PDF, "application/pdf"))
        self.assertIn("Roman%20CV.pdf", r.headers["content-disposition"])

    async def test_only_cv_files_of_limited_size(self):
        self.assertEqual((await self.upload(self.as_user("roman"), filename="photo.png")).status_code, 415)
        self.assertEqual((await self.upload(self.as_user("roman"), data=b"")).status_code, 422)
        from app.routers import cvs

        with mock.patch.object(cvs, "CV_MAX_BYTES", 10):
            self.assertEqual((await self.upload(self.as_user("roman"), data=b"x" * 11)).status_code, 413)

    async def test_other_people_cannot_see_or_use_my_cv(self):
        cv = (await self.upload(self.as_user("roman"))).json()
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs/cvs/{cv['id']}/file", headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs/cvs", headers=self.as_user("seb"))).json(), [])
        self.assertEqual((await self.add_job(self.as_user("seb"), cv_id=cv["id"])).status_code, 422)

    async def test_results_per_cv(self):
        backend = (await self.upload(self.as_user("roman"), name="Backend EN")).json()
        fullstack = (await self.upload(self.as_user("roman"), name="Fullstack EN")).json()
        roman = self.as_user("roman")
        await self.add_job(roman, company="Acme", cv_id=backend["id"])
        interviewed = (await self.add_job(roman, company="Globex", cv_id=backend["id"])).json()
        await self.add_job(roman, company="Initech", cv_id=backend["id"], status="found")
        await self.add_job(roman, company="Hooli", cv_id=fullstack["id"], status="rejected")
        await self.http.patch(f"{API_PREFIX}/jobs/{interviewed['id']}", json={"status": "interview"}, headers=roman)
        await self.http.patch(f"{API_PREFIX}/jobs/{interviewed['id']}", json={"status": "rejected"}, headers=roman)
        listed = {cv["name"]: cv for cv in (await self.http.get(f"{API_PREFIX}/jobs/cvs", headers=roman)).json()}
        self.assertEqual({k: listed["Backend EN"][k] for k in ("sent", "interviews", "offers", "rejected")}, {"sent": 2, "interviews": 1, "offers": 0, "rejected": 1})
        self.assertEqual((listed["Fullstack EN"]["sent"], listed["Fullstack EN"]["interviews"]), (1, 0))

    async def test_cv_can_be_renamed_and_detached(self):
        roman = self.as_user("roman")
        cv = (await self.upload(roman)).json()
        renamed = (await self.http.patch(f"{API_PREFIX}/jobs/cvs/{cv['id']}", json={"name": "Backend EN v2"}, headers=roman)).json()
        self.assertEqual(renamed["name"], "Backend EN v2")
        job = (await self.add_job(roman, cv_id=cv["id"])).json()
        detached = (await self.http.patch(f"{API_PREFIX}/jobs/{job['id']}", json={"cv_id": None}, headers=roman)).json()
        self.assertIsNone(detached["cv_id"])

    async def test_jobs_key_reaches_cvs(self):
        token = await self.new_key(API_KEY_SCOPE_JOBS)
        self.assertEqual((await self.upload(self.as_user("roman"))).status_code, 201)
        self.assertEqual(len((await self.http.get(f"{API_PREFIX}/jobs/cvs", headers=self.with_key(token))).json()), 1)


class ShareTest(ApiCase):
    """Each person decides who may see their job search; the other one only reads."""

    async def setup_roman(self) -> tuple[dict, dict]:
        job = (await self.add_job(self.as_user("roman"), company="Globex")).json()
        cv = (await self.http.post(f"{API_PREFIX}/jobs/cvs", params={"filename": "cv.pdf"}, content=b"%PDF-1.4 x", headers=self.as_user("roman"))).json()
        return job, cv

    async def test_hidden_until_shared(self):
        _, cv = await self.setup_roman()
        roman = self.roman.id
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs", params={"owner": roman}, headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs/cvs", params={"owner": roman}, headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs/cvs/{cv['id']}/file", headers=self.as_user("seb"))).status_code, 404)

    async def test_owner_shares_and_takes_it_back(self):
        _, cv = await self.setup_roman()
        roman, seb = self.roman.id, self.seb.id
        self.assertEqual((await self.http.put(f"{API_PREFIX}/jobs/shares/{seb}", headers=self.as_user("roman"))).status_code, 204)
        r = await self.http.get(f"{API_PREFIX}/jobs", params={"owner": roman}, headers=self.as_user("seb"))
        self.assertEqual([x["company"] for x in r.json()], ["Globex"])
        self.assertEqual(len((await self.http.get(f"{API_PREFIX}/jobs/cvs", params={"owner": roman}, headers=self.as_user("seb"))).json()), 1)
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs/cvs/{cv['id']}/file", headers=self.as_user("seb"))).status_code, 200)
        listed = (await self.http.get(f"{API_PREFIX}/jobs/shares", headers=self.as_user("seb"))).json()
        self.assertEqual([(u["username"], u["mine"], u["theirs"]) for u in listed], [("roman", "none", "view")])
        # Seb's own job search stays private: sharing is one way
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs", params={"owner": seb}, headers=self.as_user("roman"))).status_code, 404)
        await self.http.delete(f"{API_PREFIX}/jobs/shares/{seb}", headers=self.as_user("roman"))
        self.assertEqual((await self.http.get(f"{API_PREFIX}/jobs", params={"owner": roman}, headers=self.as_user("seb"))).status_code, 404)

    async def test_viewer_only_reads(self):
        job, cv = await self.setup_roman()
        await self.http.put(f"{API_PREFIX}/jobs/shares/{self.seb.id}", headers=self.as_user("roman"))
        self.assertEqual((await self.http.patch(f"{API_PREFIX}/jobs/{job['id']}", json={"status": "offer"}, headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.delete(f"{API_PREFIX}/jobs/{job['id']}", headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.delete(f"{API_PREFIX}/jobs/cvs/{cv['id']}", headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.add_job(self.as_user("seb"), cv_id=cv["id"])).status_code, 422)  # cannot attach Roman's CV

    async def test_viewer_cannot_add_to_my_table(self):
        await self.http.put(f"{API_PREFIX}/jobs/shares/{self.seb.id}", headers=self.as_user("roman"))
        r = await self.http.post(f"{API_PREFIX}/jobs", params={"owner": self.roman.id}, json={"position": "Dev", "company": "Initech"}, headers=self.as_user("seb"))
        self.assertEqual(r.status_code, 403)

    async def test_helper_adds_to_my_table_without_duplicates(self):
        await self.add_job(self.as_user("roman"), company="Acme s.r.o.")
        r = await self.http.put(f"{API_PREFIX}/jobs/shares/{self.seb.id}", json={"edit": True}, headers=self.as_user("roman"))
        self.assertEqual(r.status_code, 204)
        roman = {"owner": self.roman.id}
        # The same company in Roman's table, written differently: refused for the helper too
        dup = await self.http.post(f"{API_PREFIX}/jobs", params=roman, json={"position": "Dev", "company": "ACME"}, headers=self.as_user("seb"))
        self.assertEqual(dup.status_code, 409)
        check = (await self.http.get(f"{API_PREFIX}/jobs/check", params={**roman, "company": "acme"}, headers=self.as_user("seb"))).json()
        self.assertEqual(len(check["matches"]), 1)
        from app.routers import jobs as jobs_router

        with mock.patch.object(jobs_router.notify, "send", return_value=1) as send:
            new = await self.http.post(f"{API_PREFIX}/jobs", params=roman, json={"position": "Dev", "company": "Initech"}, headers=self.as_user("seb"))
            self.assertEqual(new.status_code, 201)
            self.assertEqual(new.json()["added_by"], self.seb.id)
            changed = await self.http.patch(f"{API_PREFIX}/jobs/{new.json()['id']}", json={"status": "interview"}, headers=self.as_user("seb"))
            self.assertEqual(changed.status_code, 200)
            await self.http.patch(f"{API_PREFIX}/jobs/{new.json()['id']}", json={"note": "call on Monday"}, headers=self.as_user("seb"))
        # Roman got two notifications (added, status), none for the note; the job is in Roman's table, not Seb's
        self.assertEqual([c.args[1:3] for c in send.call_args_list], [(self.roman.id, "jobs"), (self.roman.id, "jobs")])
        payload = send.call_args_list[0].args[3]({"jobAdded": "{name} added", "jobStatus": "", "jobStatuses": {}}, "en")
        self.assertEqual((payload["title"], payload["body"]), ("seb added", "Initech · Dev"))
        self.assertEqual([x["company"] for x in (await self.http.get(f"{API_PREFIX}/jobs", headers=self.as_user("seb"))).json()], [])
        # A helper does not delete; the owner does
        self.assertEqual((await self.http.delete(f"{API_PREFIX}/jobs/{new.json()['id']}", headers=self.as_user("seb"))).status_code, 404)

    async def test_owner_edits_without_notifying_himself(self):
        from app.routers import jobs as jobs_router

        with mock.patch.object(jobs_router.notify, "send", return_value=1) as send:
            job = (await self.add_job(self.as_user("roman"))).json()
            await self.http.patch(f"{API_PREFIX}/jobs/{job['id']}", json={"status": "offer"}, headers=self.as_user("roman"))
        send.assert_not_called()
        self.assertIsNone(job["added_by"])

    async def test_help_can_be_taken_back(self):
        await self.http.put(f"{API_PREFIX}/jobs/shares/{self.seb.id}", json={"edit": True}, headers=self.as_user("roman"))
        await self.http.put(f"{API_PREFIX}/jobs/shares/{self.seb.id}", json={"edit": False}, headers=self.as_user("roman"))
        r = await self.http.post(f"{API_PREFIX}/jobs", params={"owner": self.roman.id}, json={"position": "Dev", "company": "Initech"}, headers=self.as_user("seb"))
        self.assertEqual(r.status_code, 403)

    async def test_cannot_share_with_self_or_nobody(self):
        self.assertEqual((await self.http.put(f"{API_PREFIX}/jobs/shares/{self.roman.id}", headers=self.as_user("roman"))).status_code, 404)
        self.assertEqual((await self.http.put(f"{API_PREFIX}/jobs/shares/999", headers=self.as_user("roman"))).status_code, 404)


class McpEndpointTest(ApiCase):
    def rpc(self, method: str, params: dict | None = None) -> dict:
        return {"jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params else {})}

    async def test_needs_a_key(self):
        r = await self.http.post(f"{API_PREFIX}/mcp", json=self.rpc("tools/list"))
        self.assertEqual(r.status_code, 401)

    async def test_jobs_key_lists_job_tools(self):
        token = await self.new_key(API_KEY_SCOPE_JOBS)
        r = await self.http.post(f"{API_PREFIX}/mcp", json=self.rpc("tools/list"), headers=self.with_key(token))
        self.assertEqual({t["name"] for t in r.json()["result"]["tools"]}, set(mcp_panel.JOB_TOOLS))

    async def test_tool_call_uses_the_key(self):
        token = await self.new_key(API_KEY_SCOPE_JOBS)
        seen = {}

        def fake_api(method, path, body=None, query=None):
            seen.update(method=method, path=path, headers=mcp_panel.auth_headers())
            return {"matches": []}

        with mock.patch.object(mcp_panel, "api", side_effect=fake_api):
            r = await self.http.post(f"{API_PREFIX}/mcp", json=self.rpc("tools/call", {"name": "check_job", "arguments": {"company": "Acme"}}),
                                     headers=self.with_key(token))
        self.assertEqual(json.loads(r.json()["result"]["content"][0]["text"]), {"already_in_table": False, "matches": []})
        self.assertEqual((seen["method"], seen["path"]), ("GET", "/jobs/check"))
        self.assertEqual(seen["headers"]["Authorization"], f"Bearer {token}")


if __name__ == "__main__":
    unittest.main()
