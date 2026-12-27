"""只用临时目录、虚构会话和回环 HTTP 检查首屏与身份切换。"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase

import workbench_server as wb
from tests.test_fusion import fixture


class OnboardingTests(AioHTTPTestCase):
    async def get_application(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.execute = self.enterContext(patch.object(wb, "execute"))
        self.rehearse = self.enterContext(patch.object(wb, "rehearse"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "catalog.json"
        self.manager = wb.AuthManager()
        self.student, self.raw = fixture()
        self.raw.update(updated_at="private-time", reference=["001"])
        self.raw["student"]["campus_name"] = "private-campus"
        self.scope = wb.scope_of(self.raw)
        self.plan = dict(version=1, active=0, scope_id=self.scope,
                         plans=[dict(name="private-plan", groups=[["001"]])])
        self.plan_path = self.root / f"state_{self.scope}.json"
        return wb.create_app(self.root / "state.json", self.path, manager=self.manager)

    def sign_in(self, code="FICTITIOUS", campus="1"):
        self.manager.auth = SimpleNamespace(student_code=code, campus=campus, student_name="Mock")
        self.manager.student_data = dict(self.student, code=code, campus=campus)

    def store(self, raw=None):
        self.path.write_text(json.dumps(self.raw if raw is None else raw), encoding="utf-8")
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")

    async def get_json(self, url):
        async with self.client.get(url) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            return await response.json()

    async def check_hidden(self, *, locked):
        data = await self.get_json("/api/catalog")
        self.assertEqual(data, dict(demo=False, locked=locked, needs_scan=True, courses={},
                                    batches=[], reference=[], scope_id="locked", catalog_id="",
                                    complete=False, updated="", campus="", browsers=[]))
        self.assertIsNone(await self.get_json("/api/state"))
        headers = {"Origin": str(self.client.make_url("/")).rstrip("/")}
        async with self.client.put("/api/state", headers=headers, json=self.plan) as res:
            self.assertEqual(res.status, 401 if locked else 409)

    async def test_existing_files_hidden_without_even_loading_course_data(self):
        self.store()
        initial = self.plan_path.read_bytes()
        with patch.object(wb, "load_catalog", side_effect=AssertionError):
            await self.check_hidden(locked=True)
            self.sign_in()
            self.manager.student_data = None
            await self.check_hidden(locked=True)
        self.assertEqual(initial, self.plan_path.read_bytes())

    async def test_first_launch_and_first_verified_scan(self):
        await self.check_hidden(locked=True)
        self.sign_in()
        await self.check_hidden(locked=False)
        self.assertFalse(self.plan_path.exists())
        self.store()
        data = await self.get_json("/api/catalog")
        self.assertFalse(data["locked"])
        self.assertFalse(data["needs_scan"])
        self.assertFalse(data["demo"])
        self.assertNotIn("student", data)
        self.assertEqual(data["catalog_id"], wb.catalog_id(self.raw))
        self.assertEqual(data["courses"], self.raw["courses"])
        self.assertEqual(await self.get_json("/api/state"), self.plan)

    async def test_cache_never_conveys_prior_account_or_campus_access(self):
        self.sign_in()
        self.store()
        self.assertEqual((await self.get_json("/api/catalog"))["scope_id"], self.scope)
        self.assertEqual(await self.get_json("/api/state"), self.plan)
        self.sign_in(code="OTHER")
        await self.check_hidden(locked=False)
        self.sign_in(campus="2")
        await self.check_hidden(locked=False)
        self.sign_in()
        self.manager.student_data["code"] = "OTHER"
        await self.check_hidden(locked=False)
        self.manager.auth = self.manager.student_data = None
        await self.check_hidden(locked=True)
        self.sign_in()
        self.assertEqual(await self.get_json("/api/state"), self.plan)

    async def test_missing_damaged_or_demo_file_never_restores_stale_snapshot(self):
        self.sign_in()
        self.store()
        self.assertTrue((await self.get_json("/api/catalog"))["courses"])
        self.path.unlink()
        await self.check_hidden(locked=False)
        self.path.write_text("invalid-json", encoding="utf-8")
        await self.check_hidden(locked=False)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "invalid-json")
        self.store(dict(self.raw, demo=True))
        await self.check_hidden(locked=False)
        self.store(dict(self.raw, student={}))
        await self.check_hidden(locked=False)

    async def test_rehearsal_and_live_require_current_personal_catalog(self):
        self.store()
        msg = dict(catalog_id=wb.catalog_id(self.raw), groups=[["001"]], fixed=[])
        async with self.client.ws_connect("/ws") as ws:
            for code, campus in [(None, None), ("OTHER", "1"), ("FICTITIOUS", "2")]:
                if code is not None:
                    self.sign_in(code, campus)
                for payload in [dict(msg, type="rehearse", dry_run=True),
                                dict(msg, type="snatch", confirm_live=True, options={"mode": "live_now"})]:
                    await ws.send_json(payload)
                    reply = await ws.receive_json(timeout=2)
                    self.assertEqual(reply["type"], "error")
                    self.assertNotIn("001", reply["message"])
        self.rehearse.assert_not_awaited()
        self.execute.assert_not_awaited()

    async def test_guide_serves_only_declared_png_names(self):
        names = {"home.png", "dry.png", "result.png", "query.png", "first.png", "extra.png",
                 "order.png", "fixed.png"}
        self.assertEqual(wb.GUIDE_ASSETS, names)
        self.assertIn("welcome.js", wb.ASSETS)
        directory = self.root / "web" / "guide"
        directory.mkdir(parents=True)
        with patch.object(wb, "ROOT", self.root):
            self.assertEqual((await self.client.get("/guide/home.png")).status, 404)
            for name in names | {"other.png", "home.js"}:
                (directory / name).write_bytes(b"synthetic-data")
            for name in names:
                async with self.client.get("/guide/" + name) as res:
                    self.assertEqual(res.status, 200)
                    self.assertEqual(res.content_type, "image/png")
                    self.assertEqual(await res.read(), b"synthetic-data")
            for name in ("other.png", "home.js", "HOME.PNG", "sub/home.png"):
                self.assertEqual((await self.client.get("/guide/" + name)).status, 404)
