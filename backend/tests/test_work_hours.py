import unittest
from datetime import datetime, timedelta, timezone

from test_jobs import HAS_DB_DEPS, ApiCase

from app.constants import API_PREFIX, API_KEY_SCOPE_FULL

WORK = f"{API_PREFIX}/work"


@unittest.skipUnless(HAS_DB_DEPS, "needs aiosqlite and httpx")
class WorkHoursTest(ApiCase):
    ROUTER_NAMES = ("work_hours", "api_keys")

    async def codes(self, who: str) -> dict:
        r = await self.http.get(f"{WORK}/codes", headers=self.as_user(who))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    async def scan(self, who: str, token: str):
        return await self.http.post(f"{WORK}/scan", json={"token": token}, headers=self.as_user(who))

    async def shifts(self, who: str = "roman") -> dict:
        now = datetime.now(timezone.utc)
        params = {"from": (now - timedelta(days=7)).isoformat(), "to": (now + timedelta(days=1)).isoformat()}
        r = await self.http.get(f"{WORK}/shifts", params=params, headers=self.as_user(who))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    async def test_codes_are_personal_and_stable(self):
        roman, seb = await self.codes("roman"), await self.codes("seb")
        self.assertNotEqual(roman["code_in"], roman["code_out"])
        self.assertNotEqual(roman["code_in"], seb["code_in"])
        self.assertEqual(await self.codes("roman"), roman)

    async def test_in_then_out(self):
        codes = await self.codes("roman")
        first = (await self.scan("roman", codes["code_in"])).json()
        self.assertEqual(first["result"], "in")
        self.assertIsNone(first["shift"]["end"])
        again = (await self.scan("roman", codes["code_in"])).json()
        self.assertEqual(again["result"], "already_in")
        self.assertEqual(again["shift"]["id"], first["shift"]["id"])
        out = (await self.scan("roman", codes["code_out"])).json()
        self.assertEqual(out["result"], "out")
        self.assertIsNotNone(out["shift"]["end"])
        self.assertEqual((await self.scan("roman", codes["code_out"])).json()["result"], "not_in")

    async def test_someone_elses_code_is_refused(self):
        seb = await self.codes("seb")
        self.assertEqual((await self.scan("roman", seb["code_in"])).status_code, 403)
        self.assertEqual((await self.scan("roman", "not-a-real-code")).status_code, 404)

    async def test_reset_invalidates_old_codes(self):
        old = await self.codes("roman")
        new = (await self.http.post(f"{WORK}/codes/reset", headers=self.as_user("roman"))).json()
        self.assertNotEqual(old["code_in"], new["code_in"])
        self.assertEqual((await self.scan("roman", old["code_in"])).status_code, 404)

    async def test_api_key_cannot_clock_in(self):
        r = await self.http.post(f"{API_PREFIX}/api-keys", json={"name": "x", "scope": API_KEY_SCOPE_FULL}, headers=self.as_user("roman"))
        headers = {"Authorization": f"Bearer {r.json()['token']}"}
        self.assertEqual((await self.http.get(f"{WORK}/codes", headers=headers)).status_code, 401)

    async def test_team_sees_each_others_shifts(self):
        await self.scan("seb", (await self.codes("seb"))["code_in"])
        seen = await self.shifts("roman")
        self.assertEqual(len(seen["open"]), 1)
        self.assertEqual(seen["open"][0]["user_id"], self.seb.id)
        self.assertEqual(len(seen["shifts"]), 1)

    async def test_manual_shift_is_marked_and_cannot_overlap(self):
        start = datetime.now(timezone.utc) - timedelta(hours=10)
        body = {"start": start.isoformat(), "end": (start + timedelta(hours=8)).isoformat(), "note": "forgot to scan"}
        r = await self.http.post(f"{WORK}/shifts", json=body, headers=self.as_user("roman"))
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(r.json()["edited"])
        overlap = {"start": (start + timedelta(hours=7)).isoformat(), "end": (start + timedelta(hours=9)).isoformat()}
        self.assertEqual((await self.http.post(f"{WORK}/shifts", json=overlap, headers=self.as_user("roman"))).status_code, 409)
        backwards = {"start": body["end"], "end": body["start"]}
        self.assertEqual((await self.http.post(f"{WORK}/shifts", json=backwards, headers=self.as_user("roman"))).status_code, 422)

    async def test_only_owner_edits_a_shift(self):
        codes = await self.codes("roman")
        shift = (await self.scan("roman", codes["code_in"])).json()["shift"]
        url = f"{WORK}/shifts/{shift['id']}"
        self.assertEqual((await self.http.patch(url, json={"note": "x"}, headers=self.as_user("seb"))).status_code, 404)
        self.assertEqual((await self.http.delete(url, headers=self.as_user("seb"))).status_code, 404)
        earlier = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        fixed = (await self.http.patch(url, json={"start": earlier}, headers=self.as_user("roman"))).json()
        self.assertTrue(fixed["edited"])
        self.assertEqual((await self.http.delete(url, headers=self.as_user("roman"))).status_code, 204)

    async def test_range_is_limited(self):
        params = {"from": "2026-01-01T00:00:00Z", "to": "2026-06-01T00:00:00Z"}
        self.assertEqual((await self.http.get(f"{WORK}/shifts", params=params, headers=self.as_user("roman"))).status_code, 422)
