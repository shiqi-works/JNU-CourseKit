"""Edge link integration over isolated aiohttp loopback with a simulated extension."""
import asyncio
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from aiohttp import WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import AioHTTPTestCase

import edge_link
import workbench_server as wb
from tests.test_fusion import fixture


class EdgeLinkTests(AioHTTPTestCase):
    async def get_application(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        _, saved = fixture()
        saved["student"]["code"] = "S1"
        catalog = root / "catalog.json"
        catalog.write_text(json.dumps(saved), encoding="utf-8")
        self.network = self.enterContext(patch("edge_link.check_network", return_value=40000))
        self.enterContext(patch("edge_link.extension_dir", return_value=root))
        self.enterContext(patch("campus_direct.shutdown"))
        self.blocked = [self.enterContext(patch(name, side_effect=AssertionError)) for name in (
            "requests.sessions.Session.request", "campus_direct.ensure_started",
            "jnu_auth.open_login_window", "jnu_auth.try_extract_from_cdp", "jnu_auth.existing_login_port",
            "jnu_auth.verify_and_fetch_student", "workbench_server.execute", "scanner.scan_all")]
        # Pretend an old profile exists to catch accidental CDP auto-restore.
        self.enterContext(patch("jnu_auth.has_login_profile", return_value=True))
        self.manager = wb.AuthManager()
        return wb.create_app(root / "state.json", catalog, manager=self.manager, use_edge=True)

    async def tearDownAsync(self):
        await super().tearDownAsync()
        for call in self.blocked:
            call.assert_not_called()

    async def read(self, action="auth/status"):
        async with self.client.get("/api/" + action) as response:
            self.assertEqual(response.status, 200)
            return await response.json()

    async def prepare(self):
        origin = str(self.client.make_url("/")).rstrip("/")
        async with self.client.post("/api/edge/prepare", json={}, headers={"Origin": origin}) as res:
            self.assertEqual(res.status, 200)
            nonce = (await res.json())["nonce"]
            self.assertTrue(nonce)
            return nonce

    async def open_tab(self, ws, nonce):
        await ws.send_json({"type": "hello", "nonce": nonce})
        route = await ws.receive_json(timeout=2)
        self.assertEqual(route, {"type": "route", "port": 40000})
        await ws.send_json({"type": "opened"})
        request = await ws.receive_json(timeout=2)
        self.assertEqual(request["type"], "request")
        self.assertEqual(request["op"], "student")
        self.assertEqual(request["account"], "")
        self.assertEqual(request["body"], {})
        return request["id"]

    async def identify(self, ws, key, code="S1", campus="1"):
        data = {"code": code, "campus": campus, "name": "Sample"}
        await ws.send_json({"type": "reply", "id": key, "result": {"data": data, "date": None}})

    async def wait_until(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(.01)

    async def test_catalog_stays_locked_until_verified_and_locks_on_disconnect(self):
        status = await self.read()
        self.assertFalse(status["connected"])
        self.assertNotEqual(status["restore"], "available")
        self.assertTrue((await self.read("catalog"))["locked"])
        self.network.assert_not_called()
        nonce = await self.prepare()
        async with self.client.ws_connect("/edge", origin=edge_link.ORIGIN) as ws:
            key = await self.open_tab(ws, nonce)
            self.assertFalse((await self.read())["connected"])
            self.assertTrue((await self.read("catalog"))["locked"])
            await self.identify(ws, key)
            await self.wait_until(lambda: self.manager.auth is not None)
            status = await self.read()
            self.assertTrue(status["connected"])
            self.assertEqual(status["source"], "edge")
            self.assertEqual((status["student_code"], status["campus"]), ("S1", "1"))
            self.assertTrue(status["last_verified_at"])
            self.assertTrue((await self.read("catalog"))["courses"])
            self.assertFalse(self.manager.auth.cookie or self.manager.auth.token)
            callback = self.manager.auth.browser_request
            pending = asyncio.create_task(asyncio.to_thread(callback, "courseResult.do", {}, 10))
            req = await ws.receive_json(timeout=2)
            self.assertEqual((req["op"], req["account"]), ("courseResult.do", "S1"))
        with self.assertRaises(ValueError):
            await asyncio.wait_for(pending, 2)
        await self.wait_until(lambda: not self.manager.edge.pending)
        self.assertFalse((await self.read())["connected"])
        self.assertTrue((await self.read("catalog"))["locked"])
        self.assertIsNone(self.manager.auth)
        self.assertIsNone(self.manager.student_data)
        self.assertFalse(self.manager.opened)
        with self.assertRaises(ValueError):
            await asyncio.to_thread(callback, "courseResult.do", {}, 1)

    async def test_page_origin_nonce_expiry_and_single_use(self):
        async with self.client.post("/api/edge/prepare", json={}, headers={"Origin": "https://example.invalid"}) as response:
            self.assertEqual(response.status, 403)
        self.network.assert_not_called()
        for origin in (None, "https://example.invalid", edge_link.ORIGIN + ".invalid"):
            with self.subTest(origin=origin), self.assertRaises(WSServerHandshakeError) as denied:
                await self.client.ws_connect("/edge", origin=origin)
            self.assertEqual(denied.exception.status, 403)

        async def refused(nonce):
            async with self.client.ws_connect("/edge", origin=edge_link.ORIGIN) as ws:
                await ws.send_json({"type": "hello", "nonce": nonce})
                close = await ws.receive(timeout=2)
                self.assertEqual(close.type, WSMsgType.CLOSE)
                self.assertEqual(close.data, 1008)

        nonce = await self.prepare()
        await refused("wrong")
        self.manager.edge.expires = 0
        await refused(nonce)
        nonce = await self.prepare()
        async with self.client.ws_connect("/edge", origin=edge_link.ORIGIN) as ws:
            await self.open_tab(ws, nonce)
        await self.wait_until(lambda: self.manager.edge.ws is None)
        await refused(nonce)
        self.assertFalse((await self.read())["connected"])
        self.assertTrue((await self.read("catalog"))["locked"])

    async def test_old_workbench_buttons_cannot_start_dedicated_browser(self):
        origin = str(self.client.make_url("/")).rstrip("/")
        async with self.client.ws_connect("/ws", origin=origin):
            for endpoint in ("restore", "launch-browser", "refresh"):
                async with self.client.post("/api/auth/" + endpoint, headers={"Origin": origin},
                                            json={"manual": True}) as response:
                    self.assertEqual(response.status, 200)
                    data = await response.json()
                    self.assertFalse(data.get("auth", data)["connected"])
                    if endpoint == "launch-browser":
                        self.assertFalse(data["ok"])
        self.network.assert_not_called()
        self.assertTrue((await self.read("catalog"))["locked"])

    async def test_preexisting_proxy_failure_does_not_prepare_a_connection(self):
        self.network.side_effect = ValueError("已有系统代理")
        origin = str(self.client.make_url("/")).rstrip("/")
        async with self.client.post("/api/edge/prepare", headers={"Origin": origin}, json={}) as response:
            self.assertEqual(response.status, 400)
            self.assertIn("已有系统代理", await response.text())
        self.assertIsNone(self.manager.edge.ticket)
        self.assertFalse((await self.read())["connected"])

    async def test_pending_form_and_unauthorized_operation_do_not_connect(self):
        nonce = await self.prepare()
        async with self.client.ws_connect("/edge", origin=edge_link.ORIGIN) as ws:
            key = await self.open_tab(ws, nonce)
            await ws.send_json({"type": "reply", "id": key, "result": {"error": "pending"}})
            await self.wait_until(lambda: not self.manager.edge.pending)
            status = await self.read()
            self.assertFalse(status["connected"])
            self.assertEqual(status["restore"], "login")
            with self.assertRaises(ValueError):
                link = self.manager.edge
                await link.request(link.ws, "", "https://example.invalid/", {}, .2)
            self.assertTrue((await self.read("catalog"))["locked"])

    async def test_different_account_or_campus_relocks_catalog(self):
        for account, campus in (("S2", "1"), ("S1", "2")):
            nonce = await self.prepare()
            async with self.client.ws_connect("/edge", origin=edge_link.ORIGIN) as ws:
                key = await self.open_tab(ws, nonce)
                await self.identify(ws, key)
                await self.wait_until(lambda: self.manager.auth is not None)
                check = asyncio.create_task(asyncio.to_thread(self.manager.edge.revalidate))
                request = await ws.receive_json(timeout=2)
                self.assertEqual(request["account"], "S1")
                await self.identify(ws, request["id"], account, campus)
                self.assertIsNone(await asyncio.wait_for(check, 2))
                self.assertFalse((await self.read())["connected"])
                self.assertTrue((await self.read("catalog"))["locked"])
