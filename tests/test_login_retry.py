"""Exercise the retry clock and shutdown hooks using only fake login windows."""
import asyncio
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase

import jnu_auth
import login_network
import workbench_server as wb


class RetryClock(TestCase):
    def test_backoff_tracks_documents_not_polls(self):
        retry = login_network.LoginRetry(1234)
        now = 50
        for i, delay in enumerate([5, 10, 20, 40, 60, 60, 60, 60]):
            doc = str(i)
            retry._update("502", doc, None, now)
            retry._update("502", doc, None, now + 1)
            with patch.object(login_network.time, "monotonic", return_value=now + 1):
                self.assertEqual(retry.snapshot(), dict(retry="waiting", attempts=i,
                                                        gateway="502", seconds=delay-1))
            now += delay
            retry._update("sent", None, doc, now)
            retry._update("502", doc, None, now + 1)
            self.assertEqual(retry.state, "checking")
            self.assertIsNone(retry._waiting_for)
            self.assertEqual(retry.attempts, i + 1)
            now += 3
        retry._update("ready", None, None, now)
        self.assertEqual(retry.snapshot(), dict(retry="ready", gateway="", attempts=8, seconds=0))

    def test_changed_page_at_deadline_does_not_count_as_navigation(self):
        for outcome in ("idle", "closed", "503", "504", "ready", "loading"):
            with self.subTest(outcome=outcome):
                retry = login_network.LoginRetry(1234)
                retry._update("502", "17", None, 10)
                retry._update(outcome, None, "17", 15)
                self.assertEqual(retry.attempts, 0)
                self.assertIsNone(retry._waiting_for)
                self.assertNotEqual(retry.state, "waiting")


class LoginFlow(AioHTTPTestCase):
    async def get_application(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.enterContext(patch.object(jnu_auth, "open_login_window", return_value=43210))
        self.enterContext(patch.object(jnu_auth, "existing_login_port", return_value=43210))
        self.enterContext(patch.object(jnu_auth, "has_login_profile", return_value=False))
        self.enterContext(patch.object(jnu_auth, "is_cdp_available", return_value=True))
        self.enterContext(patch.object(jnu_auth, "try_extract_from_cdp", return_value=None))
        self.inspect = self.enterContext(patch.object(login_network.LoginRetry, "_inspect",
                                                      return_value=("502", "1234.5")))
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mgr=wb.AuthManager()
        return wb.create_app(self.root/"state.json", self.root/"catalog.json", manager=self.mgr)

    async def post(self, action):
        headers={"Origin": str(self.client.make_url("/")).rstrip("/")}
        async with self.client.post("/api/auth/"+action, json={}, headers=headers) as res:
            self.assertEqual(res.status, 200)
            return await res.json()

    async def status(self):
        async with self.client.get("/api/auth/status?window=1") as res:
            self.assertEqual(res.status, 200)
            return await res.json()

    async def launch(self):
        self.assertTrue((await self.post("launch-browser"))["ok"])
        info = await self.status()
        self.assertEqual(info["retry"], "waiting")
        self.assertEqual(info["gateway"], "502")
        self.assertEqual(set(info), {"retry", "gateway", "attempts", "seconds"})

    async def test_stop_and_duplicate_launch_do_not_restart(self):
        async with self.client.ws_connect("/ws"):
            await self.launch()
            await self.launch()
            self.assertEqual((await self.post("stop-retry"))["retry"], "stopped")
            self.assertEqual((await self.post("stop-retry"))["retry"], "stopped")
            await self.post("launch-browser")
            self.assertEqual((await self.status())["retry"], "stopped")
            self.assertEqual(self.inspect.await_count, 1)
            self.mgr.opened=False
            await self.launch()
            self.assertEqual(self.inspect.await_count, 2)

    async def test_only_last_workbench_disconnect_cancels(self):
        async with self.client.ws_connect("/ws"):
            async with self.client.ws_connect("/ws"):
                await self.launch()
            self.assertEqual((await self.status())["retry"], "waiting")
        for _ in range(30):
            if (await self.status())["retry"]=="stopped":
                break
            await asyncio.sleep(.01)
        self.assertEqual((await self.status())["retry"], "stopped")
        self.assertEqual(self.inspect.await_count, 1)

    async def test_verification_cancels_even_if_user_has_not_signed_in(self):
        async with self.client.ws_connect("/ws"):
            await self.launch()
            self.assertFalse((await self.post("refresh"))["connected"])
            self.assertEqual((await self.status())["retry"], "stopped")

    async def test_no_monitor_from_visiting_or_from_orphaned_launch(self):
        async with self.client.ws_connect("/ws"):
            self.assertEqual(await self.status(), {"gateway": ""})
        await self.post("launch-browser")
        self.inspect.assert_not_called()
