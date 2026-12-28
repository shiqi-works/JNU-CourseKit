"""Offline only: fake Edge, temporary profile, in-process handlers and no form submissions."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import managed_edge as me
import workbench_server as wb
from tests.test_fusion import fixture


class TestPage:
    """A minimal event source. No JS interpreter, Playwright driver or sockets."""
    __test__ = False

    def __init__(self):
        self.url = me.HOME
        self.main_frame = object()
        self.events = {}
        self.closed = False
        self.student = {"code": "S1", "campus": "1", "name": "Example"}
        self.calls = []
        self.inspect = "course"
        self.prompt = False
        self.reply = {"data": {"code": "1", "dataList": []}}
        self.goto = AsyncMock()
        self.bring_to_front = AsyncMock()
        self.block = None

    def is_closed(self):
        return self.closed

    def on(self, name, handler):
        self.events[name] = handler

    once = on

    def close_tab(self):
        self.closed = True
        self.events["close"](self)

    async def evaluate(self, script, args):
        if script == me.CHECK:
            return [self.inspect, ""]
        if script == me.LOGIN_PROMPT:
            return self.prompt
        if script != me.SCRIPT or args["op"] not in ("student", "programCourse.do", "capacity"):
            raise AssertionError("only the offline student, catalog and capacity fixtures are allowed")
        self.calls.append(deepcopy(args))
        if self.block:
            started, release = self.block
            started.set()
            await release.wait()
        if args["op"] == "student":
            return {"data": deepcopy(self.student)}
        if isinstance(self.reply, Exception):
            raise self.reply
        return deepcopy(self.reply)


class ManagedEdgeTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(me, "data_dir", return_value=self.root))
        self.enterContext(patch.object(wb, "_edge_path", return_value="fixture-edge.exe"))
        self.pac = self.enterContext(patch.object(me.campus_direct, "ensure_started",
                                                 return_value="http://127.0.0.1:12345/mock.pac"))
        self.forbidden = [self.enterContext(patch(name, side_effect=AssertionError(name)))
                          for name in ("edge_link.extension_dir", "edge_link.check_network",
                                       "jnu_auth.open_login_window", "jnu_auth.try_extract_from_cdp",
                                       "workbench_server.launch", "workbench_server.execute",
                                       "requests.sessions.Session.request", "aiohttp.ClientSession._request")]
        self.page = TestPage()
        self.mgr = wb.AuthManager()
        app = wb.create_app(self.root / "state.json", self.root / "catalog.json",
                            manager=self.mgr, use_managed=True)
        self.handlers = {r.resource.canonical: r.handler for r in app.router.routes() if r.method != "HEAD"}
        self.edge = self.mgr.edge
        self.create = self.enterContext(patch.object(self.edge, "_create", new_callable=AsyncMock))
        self.create.return_value = self.page
        self.edge.loop = asyncio.get_running_loop()

    async def asyncTearDown(self):
        await self.edge.close()
        for call in self.forbidden:
            call.assert_not_called()

    async def call(self, name, **body):
        request = SimpleNamespace(query={}, json=AsyncMock(return_value=body))
        response = await self.handlers["/api/" + name](request)
        return json.loads(response.text)

    async def connect(self):
        self.edge._attach(self.page)
        self.assertTrue(await self.edge.verify())
        return self.mgr.auth.browser_request

    async def test_launch_direct_to_home_without_extension_or_auth_import(self):
        self.assertNotIn("/api/edge/prepare", self.handlers)
        self.assertNotIn("/edge", self.handlers)
        before = await self.call("auth/status")
        self.assertTrue(before["managed_edge"])
        self.assertFalse(before["everyday_edge"] or before["extension_id"])
        self.assertNotEqual(before["restore"], "available")
        result = await self.call("auth/launch-browser", manual=True)
        self.assertTrue(result["ok"])
        await asyncio.wait_for(self.edge.inspector, 2)
        self.pac.assert_called_once()
        self.create.assert_awaited_once_with(self.root / ".browser_profile_edge",
                                             "fixture-edge.exe", self.pac.return_value)
        self.page.goto.assert_awaited_once()
        self.assertEqual(self.page.goto.await_args.args, ("https://jwxk.jnu.edu.cn/",))
        state = await self.call("auth/status")
        self.assertTrue(state["connected"])
        self.assertEqual((state["student_code"], state["campus"]), ("S1", "1"))
        self.assertEqual(len(self.page.calls), 1)
        self.assertTrue(await self.edge.open("fixture-edge.exe"))
        self.create.assert_awaited_once()
        self.page.goto.assert_awaited_once()

    async def test_dedicated_profile_is_only_a_restore_hint(self):
        (self.root / ".browser_profile_edge" / "Default").mkdir(parents=True)
        hint = await self.call("auth/status")
        self.assertEqual(hint["restore"], "available")
        self.assertFalse(hint["connected"] or hint["student_code"])
        self.pac.assert_not_called()
        self.create.assert_not_awaited()
        self.assertTrue((await self.call("catalog"))["locked"])

    async def test_no_campus_service_no_launch(self):
        self.pac.side_effect = OSError("simulated")
        response = await self.call("auth/launch-browser", manual=True)
        self.assertFalse(response["ok"])
        self.assertEqual(response["auth"]["restore"], "unavailable")
        self.create.assert_not_awaited()
        self.assertFalse(self.mgr.auth or self.mgr.opened)

    async def test_no_executable_no_network(self):
        self.assertFalse(await self.edge.open(None))
        self.pac.assert_not_called()
        self.create.assert_not_awaited()

    async def test_student_and_catalog_share_binding_on_worker_threads(self):
        request = await self.connect()
        self.assertTrue(self.mgr.last_verified_at)
        self.assertEqual(await asyncio.to_thread(self.mgr.revalidate), self.page.student)
        payload = {"querySetting": "fixture"}
        result = await asyncio.to_thread(request, "programCourse.do", payload, 1)
        self.assertEqual(result, self.page.reply["data"])
        self.assertEqual(self.page.calls[-1], dict(op="programCourse.do", account="S1",
                                                  campus="1", body=payload))
        self.assertEqual([c["op"] for c in self.page.calls], ["student", "student", "programCourse.do"])

    async def test_login_page_and_other_origins_are_not_verified(self):
        self.edge._attach(self.page)
        for url in ("https://icas.jnu.edu.cn/", "https://auth4.jnu.edu.cn/",
                    "https://jwxk.jnu.edu.cn.invalid/", "http://jwxk.jnu.edu.cn/",
                    "https://jwxk.jnu.edu.cn:8443/"):
            with self.subTest(url=url):
                self.page.url = url
                self.assertFalse(await self.edge.verify(manual=True))
                self.assertFalse(self.mgr.status_dict()["connected"])
        self.assertFalse(self.page.calls)

    async def test_cross_account_and_close_invalidate_requests(self):
        request = await self.connect()
        with self.assertRaises(ValueError):
            await self.edge.request(self.edge.ws, "S2", "capacity", {}, 1)
        self.page.close_tab()
        self.assertFalse(self.mgr.opened or self.mgr.auth or self.mgr.student_data)
        with self.assertRaises(ValueError):
            await asyncio.to_thread(request, "capacity", {}, 1)
        self.assertEqual(len(self.page.calls), 1)

    async def test_main_frame_navigation_discards_inflight_and_stale_requests(self):
        request = await self.connect()
        binding = self.edge.ws
        self.page.events["framenavigated"](object())
        self.assertIs(self.edge.ws, binding)
        started, release = self.page.block = (asyncio.Event(), asyncio.Event())
        flight = asyncio.create_task(self.edge.request(binding, "S1", "capacity", {}, 1))
        await asyncio.wait_for(started.wait(), 1)
        with patch.object(self.edge, "_monitor"):
            self.page.events["framenavigated"](self.page.main_frame)
        release.set()
        with self.assertRaises(ValueError):
            await flight
        self.assertFalse(self.mgr.auth)
        with self.assertRaises(ValueError):
            await asyncio.to_thread(request, "capacity", {}, 1)
        self.assertEqual(len(self.page.calls), 2)

    async def test_late_student_reply_after_close_is_ignored(self):
        self.edge._attach(self.page)
        started, release = self.page.block = (asyncio.Event(), asyncio.Event())
        task = asyncio.create_task(self.edge.verify())
        await asyncio.wait_for(started.wait(), 1)
        self.page.close_tab()
        release.set()
        self.assertFalse(await task)
        self.assertFalse(self.mgr.auth or self.mgr.opened)

    async def test_changed_account_or_campus_requires_fresh_binding(self):
        for field in ("code", "campus"):
            with self.subTest(field=field):
                self.page = TestPage()
                old = await self.connect()
                self.page.student[field] = "2"
                self.assertFalse(await self.edge.verify())
                self.assertFalse(self.mgr.auth or self.mgr.student_data)
                self.assertTrue(await self.edge.verify(manual=True))
                with self.assertRaises(ValueError):
                    await asyncio.to_thread(old, "capacity", {}, 1)
                self.page.close_tab()

    async def test_read_login_error_stops_further_requests(self):
        request = await self.connect()
        self.page.reply = {"error": "changed"}
        for _ in range(2):
            with self.assertRaises(ValueError):
                await asyncio.to_thread(request, "capacity", {}, 1)
        self.assertFalse(self.mgr.auth or self.mgr.student_data)
        self.assertEqual(len(self.page.calls), 2)

    async def test_read_failure_not_replayed(self):
        request = await self.connect()
        self.page.reply = TimeoutError()
        with self.assertRaises(ValueError):
            await asyncio.to_thread(request, "capacity", {}, 1)
        self.assertEqual([c["op"] for c in self.page.calls], ["student", "capacity"])

    def install_previous(self, code="R"):
        student, catalog = fixture()
        for src, dst in zip(student["electiveBatchList"], catalog["batches"]):
            src["name"] = dst["name"] = "轮次" + src["code"]
        scope = wb.scope_of(catalog)
        (self.root / "catalog.json").write_text(json.dumps(catalog))
        plan = dict(version=1,active=0,plans=[dict(name="keep",groups=[["001"]])],
                    scope_id=scope,batch=code)
        (self.root / f"state_{scope}.json").write_text(json.dumps(plan))
        self.page.student = student
        self.page.url = me.HOME + "xsxkapp/sys/xsxkapp/*default/grablessons.do"
        return catalog

    async def test_migrate_only_scoped_round_and_prefer_verified_manual_change(self):
        self.install_previous()
        self.page.student["electiveBatch"] = dict(code="V")
        self.page.url = me.HOME + "xsxkapp/sys/xsxkapp/*default/curriculavariable.do"
        self.edge._attach(self.page)
        self.assertEqual(self.edge.preferred, dict(code="R",name="轮次R"))
        self.assertFalse((await self.call("auth/status"))["auto_scan"])
        self.assertTrue((await self.call("catalog"))["locked"])
        self.assertTrue(await self.edge.verify())
        saved=json.loads((self.root / "last_round.json").read_text(encoding="utf8"))
        self.assertEqual(saved, dict(code="V",name="轮次V"))
        self.edge._prepare_round()
        self.assertEqual(self.edge.preferred, saved)

    async def test_missing_or_ambiguous_round_does_not_guess(self):
        self.install_previous("unknown")
        self.edge._attach(self.page)
        self.assertIsNone(self.edge.preferred)
        self.assertEqual(self.edge.round_step, "manual")
        item=self.page.student["electiveBatchList"][1]
        item["typeCode"]="02"
        self.assertTrue(await self.edge.verify())
        self.assertFalse(self.edge.round_path.exists())

    async def test_two_tabs_one_refresh_and_new_window_refreshes_again(self):
        self.install_previous()
        await self.connect()
        self.assertEqual(self.edge.preferred["code"],"R")
        self.assertTrue((await self.call("auth/status"))["auto_scan"])
        with patch.object(wb.scanner,"scan_all",return_value=({},[1,2])) as scan:
            one,two=await asyncio.gather(*(self.call("cloud/scan",auto=True,keyword="ignored",
                                                    include_qxkc=True) for _ in range(2)))
            self.assertEqual(one["scanned_count"],2)
            self.assertTrue(two["skipped"])
            self.assertEqual(scan.call_count,1)
            self.assertEqual(scan.call_args.args[2:5],(False,"",False))
            self.assertFalse((await self.call("auth/status"))["auto_scan"])
            await self.call("cloud/scan",keyword="manual")
            self.assertEqual(scan.call_args.args[3],"manual")
            self.assertEqual(scan.call_count,2)
            self.page.close_tab()
            self.page=TestPage()
            self.install_previous()
            await self.connect()
            self.assertTrue((await self.call("auth/status"))["auto_scan"])

    async def test_failed_auto_scan_leaves_previous_catalog_and_manual_retry(self):
        self.install_previous()
        await self.connect()
        with patch.object(wb.scanner,"scan_all",side_effect=OSError()) as scan:
            with self.assertRaises(wb.web.HTTPBadGateway):
                await self.call("cloud/scan",auto=True)
            self.assertFalse((await self.call("auth/status"))["auto_scan"])
            self.assertTrue((await self.call("catalog"))["complete"])
            with self.assertRaises(wb.web.HTTPConflict):
                await self.call("cloud/scan",auto=True)
            scan.assert_called_once()
        with patch.object(wb.scanner,"scan_all",return_value=({},[1])):
            self.assertTrue((await self.call("cloud/scan"))["ok"])

    async def test_login_prompt_opens_window_and_rechecks_before_background_scan(self):
        self.install_previous()
        self.page.url="https://auth4.jnu.edu.cn/"
        self.page.inspect="ready"
        self.page.prompt=True
        visible,hidden=TestPage(),TestPage()
        for page in (visible,hidden):
            page.student=deepcopy(self.page.student)
            page.url=me.HOME+"xsxkapp/sys/xsxkapp/*default/grablessons.do"
        modes=[]
        pages=iter([self.page,visible,hidden])
        async def create(*args):
            modes.append(self.edge.background)
            self.assertIsNone(self.mgr.auth)
            self.edge.context=SimpleNamespace(close=AsyncMock())
            return next(pages)
        self.create.side_effect=create
        self.assertTrue(await self.edge.open("fixture-edge.exe"))
        for _ in range(70):
            if self.mgr.auth and self.edge.page is hidden:
                break
            await asyncio.sleep(.05)
        self.assertEqual(modes,[True,False,True])
        self.assertEqual([len(p.calls) for p in (self.page,visible,hidden)],[0,1,1])
        status=await self.call("auth/status")
        self.assertTrue(status["background_edge"] and status["auto_scan"])
        self.assertFalse(status["edge_switching"])
        self.assertTrue(status["connected"])

    async def test_explicit_show_releases_old_binding_and_waits_for_user_round(self):
        self.install_previous()
        await self.edge.open("fixture-edge.exe")
        await self.edge.inspector
        old=self.mgr.auth.browser_request
        self.edge.context=SimpleNamespace(close=AsyncMock())
        page=TestPage()
        page.inspect="ready"
        self.create.return_value=page
        result=await self.call("auth/launch-browser",manual=True,show=True)
        self.assertTrue(result["auth"]["edge_switching"])
        self.assertFalse(result["auth"]["connected"])
        await self.edge.switch_task
        self.assertFalse(self.edge.background)
        self.assertEqual(self.edge.round_step,"manual")
        with self.assertRaises(ValueError):
            await asyncio.to_thread(old,"capacity",{},1)

    async def test_gateway_error_does_not_open_a_window(self):
        self.page.inspect="503"
        await self.edge.open("fixture-edge.exe")
        await self.edge.inspector
        status=await self.call("auth/status")
        self.assertEqual(status["gateway"],"503")
        self.assertTrue(status["background_edge"])
        self.assertFalse(status["edge_switching"] or status["connected"])
        self.create.assert_awaited_once()

    async def test_background_capacity_uses_bound_browser(self):
        self.install_previous()
        await self.connect()
        self.page.reply=dict(data=dict(code="1",data=dict(numberOfSelected=8,classCapacity=10)))
        response=await self.call("cloud/capacities",class_ids=["001"])
        self.assertTrue(response["live"])
        self.assertEqual(response["capacities"]["001"]["selected"],8)
        self.assertEqual([c["op"] for c in self.page.calls],["student","capacity"])
