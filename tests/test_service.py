"""Exercise the actual HTTP/WebSocket handlers. Never connect to the school."""
import asyncio
import json
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase

import fusion
import workbench_server as wb
from tests.test_fusion import fixture, result


class Flow(AioHTTPTestCase):
    async def get_application(self):
        self.enterContext(patch("requests.sessions.Session.request",side_effect=AssertionError))
        self.sender=self.enterContext(patch("fusion.send_one",return_value="accepted"))
        self.reader=self.enterContext(patch("fusion.read_results",return_value=[]))
        self.sync=self.enterContext(patch("workbench_server.read_results",return_value=[]))
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path=self.root/"catalog.json"
        self.mgr=wb.AuthManager()
        student,self.cat=fixture()
        for record,batch in zip(student["electiveBatchList"],self.cat["batches"]):
            record["beginTime"]=batch["begin_time"]="2021-01-01 00:00:00"
            record["endTime"]=batch["end_time"]="2050-01-01 00:00:00"
        self.path.write_text(json.dumps(self.cat),"utf-8")
        self.mgr.auth=SimpleNamespace(student_code=student["code"],campus="1",offset=0,student_name="mock")
        self.mgr.student_data=student
        self.mgr.checked=time.monotonic()
        self.payload=dict(type="snatch",confirm_live=True,groups=[["001","002"]],fixed=[],
                          options={"mode":"live_now"},catalog_id=wb.catalog_id(self.cat))
        return wb.create_app(self.root/"state.json",self.path,manager=self.mgr)

    def headers(self):
        return {"Origin":str(self.client.make_url("/")).rstrip("/")}

    async def test_stop_during_revalidation_keeps_account_lock(self):
        self.mgr.checked=time.monotonic()-120
        started,done=threading.Event(),threading.Event()
        def verifying():
            started.set()
            done.wait(4)
            return self.mgr.student_data
        self.mgr.revalidate=verifying
        async with self.client.ws_connect("/ws") as ws:
            await ws.send_json(self.payload)
            self.assertTrue(await asyncio.to_thread(started.wait,2))
            try:
                await ws.send_json({"type":"stop"})
                await asyncio.sleep(.05)
                res=await self.client.post("/api/auth/refresh",json={},headers=self.headers())
                self.assertEqual(res.status,409)
            finally:
                done.set()
            self.assertEqual((await ws.receive_json(timeout=2))["type"],"stopped")
            self.sender.assert_not_awaited()

    async def test_two_windows_stop_and_recover(self):
        started=asyncio.Event()
        async def block(*_):
            started.set()
            await asyncio.Event().wait()
        self.sender.side_effect=block
        async with self.client.ws_connect("/ws") as a, self.client.ws_connect("/ws") as b:
            await a.send_json(self.payload)
            await asyncio.wait_for(started.wait(),timeout=3)
            await b.send_json(self.payload)
            self.assertIn("已有任务",(await b.receive_json(timeout=2))["message"])
            self.assertEqual((await self.client.post("/api/auth/refresh",json={},headers=self.headers())).status,409)
            await a.send_json({"type":"stop"})
            self.assertEqual((await a.receive_json(timeout=2))["type"],"stopped")
            await b.send_json(self.payload)
            self.assertIn("待核验",(await b.receive_json(timeout=2))["message"])
        self.assertEqual((await (await self.client.get("/api/pending")).json())["items"][0]["cid"],"001")
        recovered=fusion.Ledger(self.root/"enrollment.sqlite3")
        self.assertEqual(recovered.rows(fusion.owner(self.mgr.auth.student_code))[0]["cid"],"001")
        self.reader.return_value=[result("001")]
        response=await self.client.post("/api/reconcile",json={},headers=self.headers())
        self.assertEqual((await response.json())["verified"],["001"])
        async with self.client.ws_connect("/ws") as once:
            await once.send_json(dict(self.payload,groups=[["002"]]))
            self.assertIn("已确认",(await once.receive_json(timeout=2))["message"])
        self.sender.assert_awaited_once()

    async def test_queue_success_with_empty_record(self):
        async with self.client.ws_connect("/ws") as ws:
            await ws.send_json(self.payload)
            events=[await ws.receive_json(timeout=2) for _ in range(3)]
            self.assertEqual(events[0]["phase"],fusion.PENDING)
            self.assertEqual(events[1]["pending_ids"],["001"])
            self.assertEqual(events[1]["class_ids"],[])
            self.assertEqual(events[2]["type"],"done")
        self.sender.assert_awaited_once()

    async def test_stale_snapshot_and_confirmation(self):
        with patch.object(wb,"catalog_id",wraps=wb.catalog_id) as digest:
            async with self.client.ws_connect("/ws") as ws:
                for _ in range(2):
                    self.assertEqual((await (await self.client.get("/api/catalog")).json())["catalog_id"],
                                     self.payload["catalog_id"])
                await ws.send_json(dict(self.payload,confirm_live=False))
                self.assertIn("本人确认",(await ws.receive_json(timeout=2))["message"])
                digest.assert_called_once()
                new=self.root/"new.json"
                new.write_text(json.dumps(dict(self.cat,updated_at="new")),"utf-8")
                new.replace(self.path)
                await ws.send_json(self.payload)
                self.assertIn("目录已经变化",(await ws.receive_json(timeout=2))["message"])
                self.assertEqual(digest.call_count,2)
        self.sender.assert_not_awaited()

    async def test_account_change(self):
        self.mgr.auth.student_code="another"
        async with self.client.ws_connect("/ws") as ws:
            await ws.send_json(self.payload)
            self.assertIn("账号",(await ws.receive_json(timeout=2))["message"])
        self.assertEqual((await self.client.get("/api/cloud/selected")).status,409)
        self.sender.assert_not_awaited()

    async def test_wish_official_and_unresolved(self):
        self.sync.side_effect=lambda _,b,k: [result("004","V")] if b=="V" else [result("001"),result("005",lab="L2")]
        data=await (await self.client.get("/api/cloud/selected")).json()
        self.assertEqual(data["wish_ids"],["004"])
        self.assertEqual(data["class_ids"],["001"])
        self.assertEqual(data["unresolved_ids"],["005"])
        self.sender.assert_not_awaited()

    async def test_old_wish_stays_pending_for_mismatched_number_or_lab(self):
        who=fusion.owner(self.mgr.auth.student_code)
        ledger=fusion.Ledger(self.root/'enrollment.sqlite3')
        ledger.reserve(who,self.cat['courses']['004'])
        for row in [dict(result("004","V"),courseNumber="OTHER"),result("004","V","L2")]:
            self.sync.side_effect=lambda _,b,k: [row] if b=="V" else []
            res=await self.client.post("/api/cloud/selected",json={},headers=self.headers())
            data=await res.json()
            self.assertEqual(data["wish_ids"],[])
            self.assertEqual(data["unresolved_ids"],["004"])
            self.assertEqual([r["cid"] for r in ledger.rows(who)],["004"])
        self.sender.assert_not_awaited()

    async def test_missing_class_backs_up_plan(self):
        data=dict(version=1,active=0,scope_id=wb.scope_of(self.cat),plans=[dict(name="old",groups=[["001"]])])
        res=await self.client.put("/api/state",json=data,headers=self.headers())
        self.assertEqual(res.status,200)
        del self.cat["courses"]["001"]
        self.path.write_text(json.dumps(self.cat),"utf-8")
        self.assertEqual(await (await self.client.get("/api/state")).json(),data)
        backup,=self.root.glob("state_*_previous.json")
        self.assertEqual(json.loads(backup.read_text("utf-8")),data)
