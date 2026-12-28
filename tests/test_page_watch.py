"""No network, actual Edge, account or credentials in these tests."""
import tempfile
import time
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from aiohttp.test_utils import AioHTTPTestCase
import edge_page
import workbench_server as wb

class Snapshot(TestCase):
    def test_only_display_states_and_no_stale_success(self):
        watch=edge_page.PageWatch()
        watch.record('signed_in')
        self.assertEqual(watch.snapshot()['page_state'],'signed_in')
        watch.record('other')
        self.assertEqual(watch.snapshot()['page_state'],'signed_in')
        watch.record('login')
        self.assertEqual(watch.snapshot()['page_state'],'login')
        watch.record('signed_in')
        watch.updated=time.monotonic()-61
        self.assertEqual(watch.snapshot()['page_state'],'expired')
        watch.record('network')
        self.assertEqual(watch.snapshot()['page_state'],'network')

class PageTests(AioHTTPTestCase):
    async def get_application(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.manager=wb.AuthManager()
        self.edge=self.enterContext(patch('workbench_server._edge_path',return_value='msedge.exe'))
        self.launch=self.enterContext(patch('workbench_server.launch'))
        self.setup=self.enterContext(patch('edge_link.check_network',side_effect=AssertionError))
        async def fake(watch):
            watch.record('signed_in')
        self.enterContext(patch.object(edge_page.PageWatch,'start',fake))
        return wb.create_app(root/'state.json',root/'catalog.json',manager=self.manager,use_edge=True)

    async def post(self, name, expected=200, origin=None):
        origin=origin or str(self.client.make_url('/')).rstrip('/')
        async with self.client.post('/api/edge/'+name,json={},headers={'Origin':origin}) as r:
            self.assertEqual(r.status,expected)
            if expected==200:
                return (await r.json())['auth']

    async def test_click_opens_fixed_home_and_never_authorizes(self):
        status=await self.post('open')
        self.launch.assert_called_once_with('https://jwxk.jnu.edu.cn/')
        self.setup.assert_not_called()
        self.assertEqual(status['page_state'],'signed_in')
        self.assertFalse(status['connected'])
        self.assertFalse(status['student_code'])
        async with self.client.get('/api/auth/status?window=1') as r:
            body=await r.json()
            self.assertEqual(body['page_state'],'signed_in')
            self.assertEqual(body['source'],'none')
            self.assertFalse(body['connected'] or body['cdp_open'])
        async with self.client.get('/api/catalog') as r:
            self.assertTrue((await r.json())['locked'])

    async def test_watch_no_reopen(self):
        await self.post('watch')
        self.launch.assert_not_called()
        self.setup.assert_not_called()

    async def test_origin_and_active_guard(self):
        await self.post('open',403,'https://example.invalid')
        self.manager.opened=True
        await self.post('watch',409)
        self.launch.assert_not_called()

    async def test_no_edge(self):
        self.edge.return_value=None
        await self.post('open',400)
        self.launch.assert_not_called()
