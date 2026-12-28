"""Loopback workbench, real execution and journal, synthetic school.

Set JNU_TEST_OFFLINE_EDGE=1 to also exercise school_request.js inside an
isolated headless Edge. The profile is fresh, networking is offline, and
the only page is locally fulfilled. All fetch calls are replaced in memory.
"""
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from aiohttp import ClientSession
from aiohttp.test_utils import AioHTTPTestCase

import managed_edge as me
import fusion
import stage2
import workbench_server as wb
from tests.test_fusion import fixture, result
from tests.test_managed_edge import TestPage


class ManagedEnrollment(AioHTTPTestCase):
    async def get_application(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.enterContext(patch.object(me.ManagedEdge, "_create", side_effect=AssertionError))
        original = ClientSession._request

        async def loopback(client, method, url, **kw):
            if urlsplit(str(url)).hostname != "127.0.0.1":
                raise AssertionError("Test HTTP is limited to the loopback workbench")
            return await original(client, method, url, **kw)

        self.enterContext(patch.object(ClientSession, "_request", loopback))
        self.student, self.cat = fixture()
        for fresh, batch in zip(self.student["electiveBatchList"], self.cat["batches"]):
            fresh["beginTime"] = batch["begin_time"] = "2021-01-01 00:00:00"
            fresh["endTime"] = batch["end_time"] = "2050-01-01 00:00:00"
        catalog = self.root / "catalog.json"
        catalog.write_text(json.dumps(self.cat), encoding="utf8")
        self.mgr = wb.AuthManager()
        self.ops, self.forms, self.rows, self.responses = [], [], [], {}
        self.eligibility, self.checks = {}, []
        self.school_clock=fusion.instant("2026-12-28 15:00:00")
        task_class=stage2.FollowUp
        self.enterContext(patch("stage2.FollowUp",side_effect=lambda path,ledger:
                                task_class(path,ledger,now=lambda:self.school_clock)))
        return wb.create_app(self.root / "state.json", catalog, manager=self.mgr, use_managed=True)

    def check_before_submit(self, decisions):
        for cid, verdict in decisions.items():
            # Even a cached positive decision must be checked again at submission time.
            self.cat["courses"][cid].update(eligibility_source="canchoose", can_select="1")
            self.eligibility[cid] = verdict
        (self.root / "catalog.json").write_text(json.dumps(self.cat), encoding="utf8")

    def school(self, op, data):
        if op in ("canchoose.do", "canchoose"):
            browser = op == "canchoose.do"
            self.ops.append("canchoose")
            cid = data["jxbid" if browser else "teachingClassId"]
            batch = data["xklcdm" if browser else "electiveBatchCode"]
            account = data["xh"] if browser else self.student["code"]
            self.checks.append((account, cid, batch))
            verdict = self.eligibility[cid]
            if verdict is None:
                return None
            kind = self.cat["courses"][cid]["teaching_class_type"]
            if not browser:
                return dict(code="1", isMajor="1", teachingClassType=kind, canSelect=verdict)
            label = {"FANKC": "方案内课程", "XGXK": "通识教育选修课"}[kind]
            text = {"1": "可以选课", "0": "不能选课", "": "请再核对"}[verdict]
            return dict(code="1", data=dict(
                studentCode=account, campus="1", electiveBatchCode=batch, isMajor="1",
                teachingClassType=kind, reasonList=[
                    f"学生:{account},教学班:{cid}", "选课轮次为:测试", f"{label}:{text}",
                    "辅修学士学位课程:学生没有方案,不能选课",
                ]))
        self.ops.append(op)
        if op=="unsuccessful.do":
            return dict(code="1",dataList=[] if data['isRead']=='1' else [
                dict(teachingClassID='004',courseName='虚构课03',deleteOperateTypeName='筛选落选',
                     deleteOperateTime='2027-01-03 11:00:00')])
        if op in ("capacity","capacity.do"):
            return dict(code="1",data=dict(classCapacity=40,numberOfSelected=39))
        if op=="publicCourse.do":
            return dict(code="1",totalCount=1,dataList=[dict(teachingClassID="004",courseNumber="03",
                  courseName="虚构课03",teacherName="测试教师",teachingClassType="XGXK",canSelect="1",
                  teachingPlace="1-16周 星期四 第3节-第4节",campus="1",credit="2.5",classCapacity=40,
                  numberOfSelected=39,hasTest="0",isConflict="0",isFull="0")])
        if op == "student":
            return dict(code="1", data=self.student)
        if op == "volunteer.do":
            self.submitted_at = time.time()
            form = json.loads(data["addParam"])["data"]
            self.forms.append(form)
            return self.responses.get(form["teachingClassId"], dict(code="1"))
        if op == "studentstatus.do":
            if getattr(self,"simulate_selection",False) and self.forms:
                self.rows.append(dict(result("004","S2"),courseNumber="03",courseName="虚构课03"))
            return dict(code="1")
        if op == "volunteerResult.do":
            return dict(code="1", dataList=[], totalCount=0)
        if op == "publicCourseResult.do":
            public = [r for r in getattr(self,"wish_rows",self.rows) if r["electiveBatchCode"] == "V"]
            return dict(code="1", dataList=public, totalCount=len(public))
        if op == "courseResult.do":
            return dict(code="1", dataList=self.rows, totalCount=len(self.rows))
        raise AssertionError(op)

    async def offline_edge(self):
        from playwright.async_api import async_playwright
        engine = await self.enterAsyncContext(async_playwright())
        context = await engine.chromium.launch_persistent_context(
            self.root / "fixture-profile", channel="msedge", headless=True,
            offline=True, service_workers="block", chromium_sandbox=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        self.addAsyncCleanup(context.close)
        url = me.HOME + "xsxkapp/sys/xsxkapp/*default/grablessons.do"

        async def offline(route):
            req = route.request
            if req.method == "GET" and req.url == url and req.is_navigation_request():
                await route.fulfill(content_type="text/html", body="<!doctype html><p>Local fixture</p>")
            else:
                await route.abort()

        await context.route("**/*", offline)
        page = await context.new_page()
        await page.goto(url)
        await page.expose_function("schoolFixture", self.school)
        await page.evaluate("""student => {
            sessionStorage.setItem('studentInfo',JSON.stringify(student))
            window.fetch = async (url, options) => {
                const u=new URL(url)
                const op=u.pathname.includes('/student/') ? 'student' : u.pathname.split('/').pop()
                const write=['volunteer.do','studentstatus.do','publicCourse.do'].includes(op)
                if (u.origin!==location.origin || options.redirect!=='error' ||
                    options.method!==(write?'POST':'GET')) throw Error('Unexpected request')
                if(op==='canchoose.do' && u.pathname!=='/xsxkapp/sys/xsxkapp/util/canchoose.do')
                    throw Error('Unexpected check path')
                const data=Object.fromEntries(write ? options.body : u.searchParams)
                const raw=await window.schoolFixture(op, data)
                if(!raw) throw Error('Simulated lost reply')
                return Response.json(raw)
            }
        }""", self.student)
        return page

    async def asyncSetUp(self):
        await super().asyncSetUp()
        if os.environ.get("JNU_TEST_OFFLINE_EDGE") == "1":
            page = await self.offline_edge()
        else:
            page = TestPage()

            async def evaluate(script, args):
                self.assertEqual(script, me.SCRIPT)
                raw = self.school(args["op"], args["body"])
                if raw is None:
                    return dict(error="network")
                return dict(data=raw["data"] if args["op"] == "student" else raw)

            page.evaluate = evaluate
        edge = self.mgr.edge
        edge.loop = asyncio.get_running_loop()
        edge._attach(page)
        self.assertTrue(await edge.verify())
        self.assertEqual(self.mgr.auth.source, "edge")
        self.ws = await self.client.ws_connect("/ws")

    async def asyncTearDown(self):
        await self.ws.close()
        await super().asyncTearDown()

    async def submit(self, **extra):
        payload = dict(type="snatch", confirm_live=True, groups=[["001", "002"]],
                       options=dict(mode="live_now"), catalog_id=wb.catalog_id(self.cat))
        await self.ws.send_json({**payload, **extra})
        events = []
        async with asyncio.timeout(6):
            while not events or events[-1]["type"] not in ("done", "error"):
                events.append(await self.ws.receive_json())
        return events

    async def test_confirmation_and_revision_are_required(self):
        for invalid in (dict(confirm_live=False), dict(catalog_id="old")):
            self.assertEqual((await self.submit(**invalid))[-1]["type"], "error")
        self.assertEqual(self.ops, ["student"])

    async def test_first_sync_recognizes_registered_class_without_plan_edits(self):
        self.cat['batches'][1]['begin_time']='2026-12-28 10:00:00'
        self.cat['courses']['004']['teacher']='测试教师'
        (self.root/'catalog.json').write_text(json.dumps(self.cat),encoding='utf8')
        self.wish_rows=[dict(result('004','V'),courseNumber='03',chooseVolunteer='1',teachingClassType='XGXK')]
        async def get(key):
            return await (await self.client.get('/api/'+key)).json()
        self.assertIsNone(await get('state'))
        self.assertIsNone((await get('auth/status'))['stage2'])
        headers={'Origin':str(self.client.make_url('/')).rstrip('/')}
        report=await (await self.client.post('/api/cloud/selected',json={},headers=headers)).json()
        self.assertEqual(report['wish_ids'],['004'])
        data=dict(version=1,scope_id=wb.scope_of(self.cat),active=0,plans=[dict(name='新方案',groups=[])],
                  fixed=report['class_ids'],registered=report['wish_ids'],registeredRanks={'004':'1'})
        rsp=await self.client.put('/api/state',json=data,headers=headers)
        self.assertEqual(rsp.status,200)
        card=(await get('auth/status'))['stage2']
        self.assertIsNotNone(card)
        self.assertEqual((card['class_id'],card['can_enable'],card['enabled']),('004',True,False))
        self.assertEqual((await get('stage2'))['stage2'],card)
        self.assertEqual(await get('state'),data)
        self.assertFalse((self.root/'stage2.json').exists())
        self.wish_rows=[]
        denied=await self.client.post('/api/stage2',json=dict(enabled=True,class_id='004',revision=card['revision']),headers=headers)
        self.assertEqual(denied.status,400)
        self.assertFalse((self.root/'stage2.json').exists())
        self.assertFalse(self.forms)

    async def test_stage2_activation_is_scoped_and_read_only(self):
        self.cat['batches'][1]['begin_time']='2026-12-28 10:00:00'
        self.cat['courses']['004']['teacher']='测试教师'
        (self.root / "catalog.json").write_text(json.dumps(self.cat), encoding="utf8")
        scope=wb.scope_of(self.cat)
        saved=dict(version=1,scope_id=scope,active=0,plans=[dict(name="P",groups=[["004"]])],registered=["004"])
        (self.root/f"state_{scope}.json").write_text(json.dumps(saved),encoding="utf8")
        self.rows=[dict(result("004","V"),courseNumber="03",chooseVolunteer="1",teachingClassType="XGXK")]
        with self.subTest():
            res=await self.client.get("/api/stage2")
            self.assertEqual(res.status,200)
            card=(await res.json())['stage2']
            self.assertTrue(card['can_enable'])
            headers={"Origin":str(self.client.make_url("/")).rstrip("/")}
            async def post(data):
                return await self.client.post("/api/stage2",json=data,headers=headers)
            valid=dict(enabled=True,class_id="004",revision=card["revision"])
            self.assertEqual((await post(dict(valid,class_id="003"))).status,400)
            enabled=(await (await post(valid)).json())['stage2']
            self.assertTrue(enabled['enabled'])
            self.assertEqual((await post(valid)).status,400)
            self.assertEqual((await post(dict(valid,enabled=False,revision=enabled['revision']))).status,200)
            self.assertEqual(self.ops,['student','volunteerResult.do','publicCourseResult.do'])
            self.assertFalse(self.forms)

    async def test_stage2_through_loopback_worker(self):
        await self.run_stage2_scenario(False)

    async def test_stage2_long_running_workbench_detects_selection_without_a_submit(self):
        await self.run_stage2_scenario(True)

    async def run_stage2_scenario(self, selected):
        self.cat["batches"][1]["begin_time"]="2026-12-28 10:00:00"
        self.cat["courses"]["004"]["teacher"]="测试教师"
        self.cat["updated_at"]="2026-12-28 10:00:00"
        path=self.root/"catalog.json"
        path.write_text(json.dumps(self.cat),encoding="utf8")
        scope=wb.scope_of(self.cat)
        saved=dict(version=1,scope_id=scope,active=0,plans=[dict(name="P",groups=[["004"]])],registered=["004"])
        (self.root/f"state_{scope}.json").write_text(json.dumps(saved),encoding="utf8")
        self.rows=[dict(result("004","V"),courseNumber="03",chooseVolunteer="1",teachingClassType="XGXK")]
        async def status():
            return (await (await self.client.get("/api/stage2")).json())['stage2']
        headers={"Origin":str(self.client.make_url("/")).rstrip("/")}
        card=await status()
        armed=await self.client.post("/api/stage2",json=dict(enabled=True,class_id="004",revision=card["revision"]),headers=headers)
        self.assertEqual(armed.status,200)
        self.assertFalse(self.forms)
        self.eligibility["004"]="1"
        self.cat["batches"][1].update(code="S2",type_code="02",begin_time=stage2.OPENS,end_time=stage2.ENDS)
        self.cat["courses"]["004"].update(batch_type="02",batch_code="S2")
        self.student["electiveBatchList"][1].update(code="S2",typeCode="02",name="第二阶段退补改轮次",
          displayXGXK="1",term="2031-S",beginTime=stage2.OPENS,endTime=stage2.ENDS)
        self.student["electiveBatch"]=self.student["electiveBatchList"][1]
        self.student["electiveBatchList"][0]["canSelect"]="0"
        self.cat["courses"]["001"]["batch_code"]="S2"
        self.cat["batches"]=self.cat["batches"][1:]
        if os.environ.get("JNU_TEST_OFFLINE_EDGE")=="1":
            await self.mgr.edge.page.evaluate("s=>sessionStorage.setItem('studentInfo',JSON.stringify(s))",self.student)
        self.rows=[dict(result("001","R"),courseNumber="01")]
        self.simulate_selection=True
        self.school_clock=stage2.OPEN+1
        def scan(*a,**kw):
            path.write_text(json.dumps(self.cat),encoding="utf8")
            return self.cat,list(self.cat["courses"])
        with patch("workbench_server.scanner.scan_all",side_effect=scan):
            if selected:
                self.rows.append(dict(result("004","S2"),courseNumber="03",courseName="虚构课03"))
                self.assertTrue(await self.mgr.edge.verify())
            else:
                response=await self.client.post("/api/cloud/scan",json=dict(auto=True),headers=headers)
                self.assertEqual(response.status,200,await response.text())
            for _ in range(145):
                await asyncio.sleep(.1)
                latest=await status()
                if latest["phase"] in ("selected","blocked","stopped"): break
        self.assertEqual(latest["phase"],"selected",(latest,self.ops))
        if selected:
            self.assertFalse(self.forms)
            self.assertNotIn('volunteer.do',self.ops)
            self.assertNotIn('unsuccessful.do',self.ops)
            self.assertNotIn('capacity.do',self.ops)
            self.assertNotIn('capacity',self.ops)
            response=await self.client.post('/api/cloud/selected',json={},headers=headers)
            data=await response.json()
            self.assertCountEqual(data['class_ids'],['001','004'])
            self.assertEqual(data['wish_ids'],[])
            return
        self.assertEqual(len(self.forms),1)
        self.assertEqual(self.forms[0]["teachingClassId"],"004")
        self.assertEqual(self.forms[0]["electiveBatchCode"],"S2")
        self.assertNotIn("chooseVolunteer",self.forms[0])
        self.assertFalse(latest["enabled"])
        self.assertEqual(len((await (await self.client.get("/api/pending")).json())["items"]),0)
        self.assertIn("unsuccessful.do",self.ops)
        self.assertIn("canchoose",self.ops)

    async def test_canchoose_rechecks_each_regular_choice_before_submit(self):
        self.check_before_submit({"001": "1", "002": "1"})
        self.responses["001"] = dict(code="0", msg="已满")
        self.rows = [result("002")]
        events = await self.submit()
        self.assertEqual(self.ops, ["student", "canchoose", "volunteer.do", "canchoose",
                                    "volunteer.do", "studentstatus.do", "courseResult.do"])
        self.assertEqual(self.checks, [("FICTITIOUS", "001", "R"), ("FICTITIOUS", "002", "R")])
        self.assertEqual([f["teachingClassId"] for f in self.forms], ["001", "002"])
        self.assertEqual(events[-2]["class_ids"], ["002"])

    async def test_canchoose_denial_or_unknown_stops_before_any_write_or_backup(self):
        for verdict in ("0", "", None):
            with self.subTest(verdict=verdict):
                self.check_before_submit({"001": verdict, "002": "1"})
                self.ops.clear()
                self.checks.clear()
                events = await self.submit()
                self.assertEqual(self.ops, ["canchoose"])
                self.assertEqual(self.checks, [("FICTITIOUS", "001", "R")])
                self.assertFalse(self.forms)
                self.assertEqual(events[0]["phase"], "未提交")
                self.assertEqual(events[-2]["pending_ids"], [])

    async def test_canchoose_wish_needs_fresh_permission_and_only_registers_wish(self):
        args = dict(groups=[["004"]], wishes={"004": 2}, options={"mode": "live_general"})
        self.check_before_submit({"004": "0"})
        rejected = await self.submit(**args)
        self.assertEqual(self.ops, ["student", "canchoose"])
        self.assertEqual(rejected[0]["phase"], "未提交")
        self.assertFalse(self.forms)
        self.eligibility["004"] = "1"
        self.rows = [result("004", "V")]
        events = await self.submit(**args)
        self.assertEqual(self.ops[2:], ["canchoose", "volunteer.do", "studentstatus.do",
                                        "volunteerResult.do", "publicCourseResult.do"])
        self.assertEqual(self.checks, [("FICTITIOUS", "004", "V")] * 2)
        self.assertEqual(len(self.forms), 1)
        self.assertEqual(self.forms[0]["chooseVolunteer"], "2")
        self.assertEqual(events[-2]["class_ids"], [])
        self.assertEqual(events[-2]["wish_ids"], ["004"])

    async def test_first_full_then_backup_confirmed_by_official_result(self):
        self.responses["001"] = dict(code="0", msg="已满")
        self.rows = [result("002")]
        events = await self.submit()
        self.assertEqual(self.ops, ["student", "volunteer.do", "volunteer.do",
                                    "studentstatus.do", "courseResult.do"])
        self.assertEqual([f["teachingClassId"] for f in self.forms], ["001", "002"])
        self.assertEqual(events[-2]["class_ids"], ["002"])
        self.assertEqual(events[-2]["pending_ids"], [])
        self.assertEqual((await self.submit())[-1]["type"], "error")
        self.assertEqual(len(self.forms), 2)

    async def test_armed_waits_for_opening_and_submits_once(self):
        opening = datetime.fromtimestamp(time.time() + .8, tz=timezone.utc)
        self.cat["batches"][0]["begin_time"] = opening.isoformat()
        self.mgr.student_data["electiveBatchList"][0]["beginTime"] = opening.isoformat()
        (self.root / "catalog.json").write_text(json.dumps(self.cat), encoding="utf8")
        self.rows = [result("001")]
        events = await self.submit(groups=[["001"]], options={"mode": "live_arm"})
        self.assertIn("待命", events[0]["text"])
        self.assertGreaterEqual(self.submitted_at, opening.timestamp())
        self.assertEqual(len(self.forms), 1)
        self.assertEqual(events[-2]["class_ids"], ["001"])

    async def test_explicit_conflict_does_not_switch_or_retry(self):
        self.responses["001"] = dict(code="-1", msg="时间冲突")
        events = await self.submit()
        self.assertEqual(self.ops, ["student", "volunteer.do"])
        self.assertEqual(events[0]["phase"], "已拒绝")
        self.assertEqual(events[-2]["class_ids"], [])

    async def test_timeout_is_not_replayed_even_if_submitted_again(self):
        self.responses["001"] = None
        events = await self.submit()
        self.assertEqual(events[-2]["pending_ids"], ["001"])
        self.assertEqual((await self.submit())[-1]["type"], "error")
        self.assertEqual(self.ops, ["student", "volunteer.do", "courseResult.do"])

    async def test_queue_success_is_not_a_confirmed_class(self):
        self.rows = [result("002")]
        events = await self.submit()
        self.assertEqual(events[-2]["class_ids"], [])
        self.assertEqual(events[-2]["pending_ids"], ["001"])
        self.assertEqual(len(self.forms), 1)

    async def test_wish_is_registered_but_not_selected(self):
        self.rows = [result("004", "V")]
        events = await self.submit(groups=[["004"]], wishes={"004": 2},
                                   options={"mode": "live_general"})
        self.assertEqual(self.forms[0]["chooseVolunteer"], "2")
        self.assertEqual(self.ops[-2:], ["volunteerResult.do", "publicCourseResult.do"])
        self.assertEqual(events[-2]["class_ids"], [])
        self.assertEqual(events[-2]["wish_ids"], ["004"])

    async def test_old_pending_public_wish_recovers_during_sync_without_any_submission(self):
        ledger = fusion.Ledger(self.root / "enrollment.sqlite3")
        who = fusion.owner(self.student["code"])
        wish = self.cat["courses"]["004"]
        ledger.reserve(who, wish)
        self.rows = [result("001"), dict(result("004", "V"), teachingClassType="XGXK",
                     chooseVolunteer="1", courseNumber="03", studentCode=self.student["code"], campus="1")]
        headers = {"Origin": str(self.client.make_url("/")).rstrip("/")}
        for _ in range(2):
            res = await self.client.post("/api/cloud/selected", json={}, headers=headers)
            self.assertEqual(res.status, 200)
            data = await res.json()
            self.assertEqual(data["class_ids"], ["001"])
            self.assertEqual(data["wish_ids"], ["004"])
            self.assertEqual(data["unresolved_ids"], [])
            self.assertEqual(data["pending_items"], [])
            self.assertEqual(next(row["wish"] for row in data["items"] if row["class_id"]=="004"), "1")
        self.assertEqual(ledger.rows(who), [])
        self.assertEqual([r["cid"] for r in ledger.rows(who, "confirmed")], ["004"])
        with self.assertRaises(ValueError):
            ledger.reserve(who, wish)
        self.assertFalse(self.forms)
        self.assertNotIn("volunteer.do", self.ops)
        self.assertNotIn("studentstatus.do", self.ops)
