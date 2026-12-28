import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase

import workbench_server as wb
from tests.test_fusion import fixture


class WorkbenchTests(AioHTTPTestCase):
    async def get_application(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        catalog = root / "mock.json"
        self.student, raw = fixture()
        raw["courses"] = {cid: raw["courses"][cid] for cid in ("001", "002")}
        raw["courses"]["001"].update(selected=4, capacity=4)
        raw["courses"]["002"].update(selected=1, capacity=4)
        catalog.write_text(json.dumps(raw), encoding="utf-8")
        self.manager = wb.AuthManager()
        return wb.create_app(root / "state.json", catalog, manager=self.manager)

    def verify_fake_session(self, code="FICTITIOUS", campus="1"):
        self.manager.auth = SimpleNamespace(student_code=code, campus=campus,
                                            student_name="Mock", offset=0)
        self.manager.student_data = dict(self.student, code=code, campus=campus)
        self.manager.checked = time.monotonic()

    async def assert_empty_catalog(self):
        data = await (await self.client.get("/api/catalog")).json()
        self.assertFalse(data["demo"])
        self.assertTrue(data["needs_scan"])
        self.assertEqual(data["courses"], {})
        self.assertEqual(data["batches"], [])
        self.assertEqual(data["reference"], [])
        self.assertIsNone(await (await self.client.get("/api/state")).json())
        return data

    async def test_assets(self):
        for name in ["", *wb.ASSETS]:
            async with self.client.get("/" + name) as response:
                self.assertEqual(response.status, 200, name)
                self.assertTrue(await response.read())
        self.assertEqual((await self.client.get("/README.txt")).status, 404)

    async def test_catalog_clock(self):
        # Even a fully populated catalog must stay hidden on a fresh launch.
        self.assertTrue((await self.assert_empty_catalog())["locked"])
        self.verify_fake_session()
        data = await (await self.client.get("/api/catalog")).json()
        self.assertNotIn("student", data)
        self.assertFalse(data.get("locked"))
        self.assertEqual(set(data["courses"]), {"001", "002"})
        self.assertIsInstance((await (await self.client.get("/api/clock")).json())["now"], int)

    async def test_state(self):
        self.verify_fake_session()
        catalog = await (await self.client.get("/api/catalog")).json()
        origin = str(self.client.make_url("/")).rstrip("/")
        headers = {"Origin": origin}
        state = {"version": 1, "active": 0, "scope_id": catalog["scope_id"],
                 "plans": [{"name": "test", "groups": [["001", "002"]]}]}
        self.assertIsNone(await (await self.client.get("/api/state")).json())
        self.assertEqual((await self.client.put("/api/state", json=state, headers=headers)).status, 200)
        self.assertEqual((await self.client.put("/api/state", json={}, headers=headers)).status, 400)
        self.assertEqual((await self.client.put("/api/state", json=state, headers={"Origin": "https://example.org"})).status, 403)
        self.assertEqual(await (await self.client.get("/api/state")).json(), state)
        # Switching identity or campus must hide the cached plan as well as its catalog.
        self.manager.auth = self.manager.student_data = None
        self.assertTrue((await self.assert_empty_catalog())["locked"])
        self.verify_fake_session(code="OTHER")
        await self.assert_empty_catalog()
        self.verify_fake_session(campus="2")
        await self.assert_empty_catalog()
        self.verify_fake_session()
        self.assertEqual(await (await self.client.get("/api/state")).json(), state)

    async def test_rehearsal(self):
        self.verify_fake_session()
        catalog = await (await self.client.get("/api/catalog")).json()
        async with self.client.ws_connect("/ws") as ws:
            msg = {"type": "rehearse", "groups": [["001", "002"]], "dry_run": False,
                   "catalog_id": catalog["catalog_id"], "delay": 50}
            await ws.send_json(msg)
            self.assertEqual((await ws.receive_json(timeout=2))["type"], "error")
            await ws.send_json(dict(msg, dry_run=True))
            events = [await ws.receive_json(timeout=2) for _ in range(5)]
            self.assertEqual([m.get("phase") for m in events], ["模拟入队", "满员，切换备选", "模拟入队", "模拟确认", None])
            self.assertEqual(events[3]["rank"], 2)
            self.assertEqual(events[4]["type"], "done")
            await ws.send_json(dict(msg, dry_run=True, delay=1000))
            await ws.receive_json(timeout=2)
            await ws.send_json({"type": "stop"})
            self.assertEqual((await ws.receive_json(timeout=2))["type"], "stopped")
            # Real live snatch must reject without explicit confirm_live=True
            await ws.send_json({"type": "snatch", "groups": [["001"]], "confirm_live": False,
                                "catalog_id": catalog["catalog_id"]})
            self.assertEqual((await ws.receive_json(timeout=2))["type"], "error")

    async def test_auth_and_diagnostics_routes(self):
        origin = str(self.client.make_url("/")).rstrip("/")
        headers = {"Origin": origin}
        with patch.object(wb.jnu_auth, "is_cdp_available", return_value=False):
            st = await (await self.client.get("/api/auth/status")).json()
            self.assertIn("connected", st)
            self.assertIn("cdp_open", st)
        for endpoint in ("import-curl", "assist-login"):
            res = await self.client.post("/api/auth/"+endpoint, json={}, headers=headers)
            self.assertEqual(res.status,404)
        with patch.object(wb.jnu_auth,"try_extract_from_cdp",side_effect=AssertionError):
            res = await (await self.client.post("/api/auth/refresh",json={},headers=headers)).json()
            self.assertFalse(res["connected"])
        with patch.object(wb.AuthManager, "run_diagnostics", return_value={"checked_at": "12:00:00", "all_ok": True, "checks": []}):
            res = await (await self.client.post("/api/diagnostics", json={}, headers=headers)).json()
            self.assertTrue(res["all_ok"])

    async def test_window_check_reports_only_gateway_code(self):
        with patch.object(wb.AuthManager, "gateway_code", return_value="502") as read:
            ordinary = await (await self.client.get("/api/auth/status")).json()
            read.assert_not_called()
            self.assertNotIn("gateway", ordinary)
            check = await (await self.client.get("/api/auth/status?window=1")).json()
            self.assertEqual(check, {"gateway": "502"})
            read.assert_called_once()

    async def test_launch(self):
        with wb.bind(0) as first:
            first.listen()
            port = first.getsockname()[1]
            with wb.bind(port) as second:
                self.assertGreater(second.getsockname()[1], port)
        url="http://127.0.0.1:8765/"
        with patch.object(wb,"_edge_path",return_value="msedge.exe"), \
                patch.object(wb.subprocess,"Popen") as launch:
            wb.launch(url)
            self.assertEqual(launch.call_args.args[0],["msedge.exe",url])
        with patch.object(wb,"_edge_path",return_value=None), \
                patch.object(wb.os, "startfile", create=True) as system_open, \
                patch.object(wb.webbrowser,"open") as browser_open, \
                patch.object(wb, "browsers", side_effect=AssertionError):
            wb.launch(url)
            (system_open if wb.os.name=="nt" else browser_open).assert_called_once_with(url)


if __name__ == "__main__":
    unittest.main()
