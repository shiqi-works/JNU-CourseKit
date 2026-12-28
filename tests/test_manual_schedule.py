"""Isolated, loopback-only manual timetable tests."""
import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from manual_schedule import register_manual
from tests.test_fusion import fixture
from workbench_server import AuthManager, create_app, local_only, scope_of


def course(**changes):
    row = dict(name="流体力学", teacher="周老师", room="教学楼 204", day=6,
               start=11, end=12, weeks="1,3,5-12,53", **{"from": "", "to": ""})
    return {**row, **changes}


class ManualSchedule(AioHTTPTestCase):
    async def get_application(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "manual_schedule.json"
        self.identity = "guest"
        app = web.Application(middlewares=[local_only])
        register_manual(app, self.path, lambda request: self.identity)
        return app

    async def current(self):
        response = await self.client.get("/api/manual")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return await response.json()

    async def save(self, data):
        origin = str(self.client.make_url("/")).rstrip("/")
        return await self.client.put("/api/manual", data=json.dumps(data),
                                     headers={"Origin": origin, "Content-Type": "application/json"})

    async def test_campuses_and_edits(self):
        blank = await self.current()
        self.assertEqual(blank, dict(revision=blank["revision"], campus="zhuhai", zhuhai=[], panyu=[]))
        self.assertFalse(self.path.exists())
        panyu = course(**{"from": "16:40", "to": "17:30"})
        zhuhai = course(name="实践课", start=13, end=13)
        new = dict(blank, campus="zhuhai", panyu=[panyu], zhuhai=[zhuhai])
        response = await self.save(new)
        self.assertEqual(response.status, 200)
        saved = await response.json()
        self.assertNotEqual(saved["revision"], blank["revision"])
        self.assertEqual(await self.current(), dict(new, revision=saved["revision"]))
        saved["panyu"][0].update(room="实验楼 101", day=1, start=7, end=8)
        response = await self.save(dict(saved, zhuhai=[], campus="panyu"))
        revised = await response.json()
        self.assertEqual(revised["panyu"], saved["panyu"])
        self.assertEqual(revised["zhuhai"], [])
        self.assertEqual(await self.current(), revised)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    async def test_isolation_and_login_changes(self):
        guest = await self.current()
        self.identity = "user-a"
        a = await self.current()
        self.assertNotEqual(a["revision"], guest["revision"])
        self.assertEqual((await self.save(guest)).status, 409)
        a = await (await self.save(dict(a, zhuhai=[course()]))).json()
        self.identity = "user-b"
        b = await self.current()
        self.assertEqual(b["zhuhai"], [])
        self.assertEqual((await self.save(a)).status, 409)
        b = await (await self.save(dict(b, panyu=[course(name="高数")]))).json()
        self.assertEqual(await self.current(), b)
        self.identity = "guest"
        self.assertEqual(await self.current(), guest)
        self.identity = "user-a"
        self.assertEqual(await self.current(), a)

    async def test_two_tabs_and_undo(self):
        first = await self.current()
        responses = await asyncio.gather(self.save(dict(first, campus="panyu")),
                                         self.save(dict(first, panyu=[course()])))
        self.assertEqual(sorted(r.status for r in responses), [200, 409])
        winner = await next(r for r in responses if r.status == 200).json()
        self.assertEqual(await self.current(), winner)
        undo = await self.save(dict(first, revision=winner["revision"]))
        self.assertEqual(undo.status, 200)
        self.assertEqual((await self.save(first)).status, 409)

    async def test_invalid_input_keeps_original(self):
        first = await self.current()
        saved = await (await self.save(dict(first, panyu=[course()]))).json()
        original = self.path.read_bytes()
        invalid = [
            {}, None, [], dict(saved, campus="other"), dict(saved, unknown=True),
            dict(saved, zhuhai=[course()] * 201), dict(saved, zhuhai=[course(end=14)]),
            dict(saved, zhuhai=""), dict(saved, revision=None),
        ]
        for row in (None, {}, course(name=" "), course(name="\ud800"), course(room="a" * 161),
                    course(day=True), course(day=7), course(start=0), course(end=10), course(end=13),
                    course(start=1.5), course(weeks="9-2"), course(weeks="3-54"), course(weeks="0"),
                    course(weeks="1,,2"), course(weeks=""), course(weeks=3), course(class_id="001"),
                    course(to="08:00"), course(**{"from": "08:30", "to": "08:00"}),
                    course(**{"from": "23:00", "to": "24:00"})):
            invalid.append(dict(saved, panyu=[row]))
        for payload in invalid:
            with self.subTest(payload=payload):
                self.assertEqual((await self.save(payload)).status, 400)
        self.assertEqual(self.path.read_bytes(), original)

    async def test_damaged_store_and_disk_failure(self):
        first = await self.current()
        saved = await (await self.save(dict(first, panyu=[course()]))).json()
        original = self.path.read_bytes()
        with patch("manual_schedule.os.fsync", side_effect=OSError):
            response = await self.save(dict(saved, panyu=[]))
        self.assertEqual(response.status, 500)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), original)
        bad = json.loads(original)
        next(iter(bad.values()))["data"]["panyu"][0]["day"] = 9
        for contents in (b"{", b"[]", json.dumps(bad).encode()):
            self.path.write_bytes(contents)
            self.assertEqual((await self.client.get("/api/manual")).status, 500)
            self.assertEqual((await self.save(saved)).status, 500)
            self.assertEqual(self.path.read_bytes(), contents)

    async def test_no_cross_origin_changes(self):
        first = await self.current()
        self.assertEqual((await self.client.put("/api/manual", json=first)).status, 403)
        wrong = {"Origin": "http://example.invalid"}
        self.assertEqual((await self.client.get("/api/manual", headers=wrong)).status, 403)
        self.assertEqual((await self.client.put("/api/manual", json=first, headers=wrong)).status, 403)
        self.assertFalse(self.path.exists())


class ManualWorkbench(AioHTTPTestCase):
    async def get_application(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.manager = AuthManager()
        student, self.catalog = fixture()
        self.manager.auth = SimpleNamespace(student_code=student["code"], campus=student["campus"])
        self.manager.student_data = student
        self.path = self.root / "catalog.json"
        self.path.write_text(json.dumps(self.catalog), "utf-8")
        return create_app(self.root / "state.json", self.path, manager=self.manager)

    async def test_workbench_scope_and_official_data_unchanged(self):
        catalog = self.path.read_bytes()
        guest = {"X-Plan-Scope": "guest"}
        account = {"X-Plan-Scope": scope_of(self.catalog),
                   "Origin": str(self.client.make_url("/")).rstrip("/")}
        data = await (await self.client.get("/api/manual", headers=account)).json()
        response = await self.client.put("/api/manual", headers=account, json=dict(data, panyu=[course()]))
        self.assertEqual(response.status, 200)
        saved = await response.json()
        self.assertEqual(saved["panyu"], [course()])
        self.assertEqual((await self.client.get("/api/manual", headers={"X-Plan-Scope": "old"})).status, 409)
        self.assertEqual((await (await self.client.get("/api/manual", headers=guest)).json())["panyu"], [])
        self.manager.auth = None
        self.assertEqual((await self.client.get("/api/manual", headers=account)).status, 401)
        self.assertEqual((await self.client.put("/api/manual", headers=account, json=saved)).status, 401)
        self.assertEqual((await (await self.client.get("/api/manual", headers=guest)).json())["panyu"], [])
        self.assertEqual(self.path.read_bytes(), catalog)
        self.assertFalse(list(self.root.glob("state*.json")))
