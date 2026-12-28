"""No real browser or network. Verify the changeover out of an existing session."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import managed_edge as me
from tests.test_managed_edge import TestPage
from workbench_server import AuthManager


class StageRound(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(me, "data_dir", return_value=self.root))
        self.mgr = AuthManager()
        self.edge = me.ManagedEdge(self.mgr)
        self.page = TestPage()
        self.saved = {"code":"PREV", "name":"珠海第一阶段"}
        self.edge.round_path.write_text(json.dumps(self.saved), encoding="utf8")
        self.edge._attach(self.page)
        self.addAsyncCleanup(self.edge.close)

    async def test_priority_and_cancellation(self):
        self.assertEqual(self.edge.preferred, self.saved)
        self.edge.stage2_active = lambda: True
        self.edge._prepare_round()
        self.assertIsNone(self.edge.preferred)
        self.assertEqual(self.edge.round_step,"pending")
        self.page.evaluate = AsyncMock(return_value=dict(step="selected",name="第二阶段选课轮次",code="NEW"))
        await self.edge._resume_round(self.page,self.edge.ws)
        self.assertEqual(self.edge.preferred["code"],"NEW")
        self.assertEqual(self.edge.round_step,"selected")
        self.edge.stage2_active = lambda: False
        await self.edge._resume_round(self.page,self.edge.ws)
        self.assertEqual(self.edge.round_step,"manual")
        self.page.evaluate.assert_awaited_once()
        self.edge._prepare_round()
        self.assertEqual(self.edge.preferred, self.saved)

    async def test_refresh_invalidates_the_old_binding(self):
        self.edge.context = SimpleNamespace(pages=[self.page], close=AsyncMock())
        self.page.url = me.HOME+"xsxkapp/sys/xsxkapp/*default/grablessons.do"
        self.mgr.auth = object()
        old = self.edge.ws
        self.edge._navigate = AsyncMock()
        self.assertFalse(await self.edge.refresh_stage2_round())
        self.edge.stage2_active = lambda: True
        self.edge.background = False
        self.assertFalse(await self.edge.refresh_stage2_round())
        self.assertIs(self.edge.ws, old)
        self.edge.background = True
        self.assertTrue(await self.edge.refresh_stage2_round())
        await self.edge.inspector
        self.assertIsNone(self.mgr.auth)
        self.assertIsNot(self.edge.ws, old)
        self.edge._navigate.assert_awaited_once_with(self.page)
        self.assertEqual(self.edge.round_step,"pending")

    async def test_stale_landing_account_cannot_skip_round_selection(self):
        self.edge.stage2_active = lambda: True
        self.edge._prepare_round()
        visited = []
        async def evaluate(script,args):
            if script == me.CHECK:
                return ["course",""]
            if script == me.LOGIN_PROMPT:
                return False
            if script == me.ROUND:
                visited.append(args.copy())
                self.page.url = me.HOME+"xsxkapp/sys/xsxkapp/*default/grablessons.do"
                return dict(step="entering",name="第二阶段",code="NEW")
            raise AssertionError("Unexpected request")
        self.page.evaluate=evaluate
        with patch.object(self.edge,"verify",new_callable=AsyncMock,return_value=True) as verify:
            with patch("managed_edge.asyncio.sleep",new_callable=AsyncMock):
                await self.edge._watch(self.page)
            verify.assert_awaited_once()
        self.assertEqual(visited,[dict(step="pending",stage2=True)])
