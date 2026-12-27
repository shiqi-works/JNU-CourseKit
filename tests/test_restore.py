"""Read-only school confirmation and per-workbench restoration with synthetic identities."""
import asyncio
import json
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from aiohttp.test_utils import AioHTTPTestCase

import jnu_auth
import login_network
import workbench_server as wb
from tests.test_fusion import fixture


class Restore(AioHTTPTestCase):
    async def get_application(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.student,self.catalog=fixture()
        path=self.root/'catalog.json'
        path.write_text(json.dumps(self.catalog),encoding='utf8')
        self.profile=self.enterContext(patch.object(jnu_auth,'has_login_profile',return_value=True))
        self.open=self.enterContext(patch.object(jnu_auth,'open_login_window',return_value=51234))
        self.port=self.enterContext(patch.object(jnu_auth,'existing_login_port',return_value=51234))
        self.enterContext(patch.object(jnu_auth,'list_cdp_tabs',return_value=('local',[
            {'type':'page','url':'https://jwxk.jnu.edu.cn/'}])))
        self.inspect=self.enterContext(patch.object(login_network.LoginRetry,'_inspect',return_value=('course',None)))
        self.fake=jnu_auth.AuthContext('fictional_cookie','fictional_session',student_code='FICTITIOUS')
        self.read=self.enterContext(patch.object(jnu_auth,'try_extract_from_cdp',return_value=self.fake))
        self.response=Mock(status_code=200,headers={},text='{}')
        self.response.json.return_value={'code':1,'data':self.student}
        self.get=self.enterContext(patch.object(jnu_auth.requests,'get',return_value=self.response))
        self.enterContext(patch.object(requests.sessions.Session,'request',side_effect=AssertionError))
        self.submit=self.enterContext(patch.object(wb,'execute',side_effect=AssertionError))
        self.scan=self.enterContext(patch.object(wb.scanner,'scan_all',side_effect=AssertionError))
        self.manager=wb.AuthManager()
        return wb.create_app(self.root/'state.json',path,manager=self.manager)

    async def read_json(self,path='auth/status'):
        async with self.client.get('/api/'+path) as r:
            self.assertEqual(200,r.status)
            text=await r.text()
            self.assertNotIn('fictional_session',text)
            self.assertNotIn('fictional_cookie',text)
            return json.loads(text)

    async def post(self,action='restore', **payload):
        headers={'Origin':str(self.client.make_url('/')).rstrip('/')}
        async with self.client.post('/api/auth/'+action,headers=headers,json=payload) as r:
            self.assertEqual(200,r.status)
            return await r.json()

    async def wait_result(self):
        for _ in range(100):
            status=await self.read_json()
            if status['restore']!='checking':
                return status
            await asyncio.sleep(.02)
        self.fail('automatic verification did not finish')

    async def test_no_automatic_activity_for_first_use(self):
        self.profile.return_value=False
        self.assertEqual((await self.read_json())['restore'],'none')
        async with self.client.ws_connect('/ws'):
            self.assertFalse((await self.post())['connected'])
        self.open.assert_not_called()
        self.read.assert_not_called()
        self.get.assert_not_called()

    async def test_verified_only_then_reveal_saved_catalog(self):
        self.assertEqual((await self.read_json())['restore'],'available')
        self.assertTrue((await self.read_json('catalog'))['locked'])
        self.assertIsNone(await self.read_json('state'))
        self.open.assert_not_called()
        async with self.client.ws_connect('/ws'):
            await self.post()
            self.assertTrue((await self.wait_result())['connected'])
            self.assertEqual(await self.read_json('auth/status?window=1'),{'connected':True})
            self.assertTrue((await self.read_json('catalog'))['courses'])
            self.assertTrue((await self.post())['connected'])
            self.open.assert_called_once()
            self.get.assert_called_once()
            self.assertFalse(self.get.call_args.kwargs['allow_redirects'])
        self.assertEqual((await self.read_json())['restore'],'none')
        self.manager.checked=time.monotonic()-95
        self.assertEqual((await self.read_json())['restore'],'available')
        self.scan.assert_not_called()
        self.submit.assert_not_called()

    async def test_explicit_recheck_without_saved_profile_and_closed_form(self):
        self.profile.return_value=False
        self.inspect.return_value=('ready',None)
        async with self.client.ws_connect('/ws'):
            await self.post(manual=True)
            self.assertEqual((await self.wait_result())['restore'],'login')
            self.port.return_value=None
            self.assertEqual((await self.read_json('auth/status?window=1'))['retry'],'closed')
            self.open.assert_called_once()
            self.port.return_value=51234
            self.inspect.return_value=('course',None)
            await self.post(manual=True)
            self.assertTrue((await self.wait_result())['connected'])
            self.assertEqual(self.open.call_count,2)
            self.scan.assert_not_called()
            self.submit.assert_not_called()

    async def test_closed_tab_with_browser_running_is_not_a_login_form(self):
        self.inspect.return_value=('ready',None)
        async with self.client.ws_connect('/ws'):
            await self.post()
            self.assertEqual((await self.wait_result())['restore'],'login')
            with patch.object(jnu_auth,'list_cdp_tabs',return_value=('local',[])):
                self.assertEqual((await self.read_json('auth/status?window=1'))['retry'],'closed')
                self.assertFalse((await self.post('refresh'))['cdp_open'])
            self.read.assert_not_called()
            self.open.assert_called_once()
            self.get.assert_not_called()

    async def test_multiple_pages_never_pick_an_account(self):
        self.inspect.return_value=('ambiguous',None)
        async with self.client.ws_connect('/ws'):
            await self.post(manual=True)
            result=await self.wait_result()
            self.assertEqual(result['restore'],'unavailable')
            self.assertIn('只保留一个',result['error'])
            self.read.assert_not_called()
            self.get.assert_not_called()
            self.assertTrue((await self.read_json('catalog'))['locked'])

    async def test_mismatched_owner_does_not_reveal_previous_catalog(self):
        self.fake.student_code=self.student['code']='OTHER'
        async with self.client.ws_connect('/ws'):
            await self.post()
            self.assertTrue((await self.wait_result())['connected'])
            self.assertEqual((await self.read_json('catalog'))['courses'],{})
            self.assertIsNone(await self.read_json('state'))

    async def test_timeout_gateway_and_invalid_responses_are_not_expiry(self):
        async with self.client.ws_connect('/ws'):
            for status in [502,503,504,429,403,302,200,'timeout']:
                with self.subTest(status=status):
                    self.response.status_code=status
                    self.response.json.return_value={'code':1,'data':dict(self.student,code='OTHER')}
                    self.get.side_effect=requests.Timeout() if status=='timeout' else None
                    await self.post()
                    result=await self.wait_result()
                    self.assertFalse(result['connected'])
                    self.assertEqual(result['restore'],'unavailable')
                    self.assertNotIn('重新登录',result['error'])
                    self.assertEqual(result['student_code'],'')
                    self.assertTrue((await self.read_json('catalog'))['locked'])
            self.get.side_effect=None
            self.response.status_code=200
            self.response.json.return_value={'code':1,'data':self.student}
            await self.post()
            self.assertTrue((await self.wait_result())['connected'])

    async def test_explicit_challenge_and_login_form(self):
        async with self.client.ws_connect('/ws'):
            for code in (401,302):
                self.response.status_code=code
                self.response.headers={'Location':'https://icas.jnu.edu.cn/cas/login'}
                await self.post()
                self.assertEqual((await self.wait_result())['restore'],'login')
            self.inspect.return_value=('ready',None)
            await self.post()
            self.assertEqual((await self.wait_result())['restore'],'login')
            self.assertEqual(self.get.call_count,2)
            self.assertEqual(self.read.call_count,2)
            self.assertTrue((await self.read_json('catalog'))['locked'])

    async def test_dedicated_port_disappears(self):
        self.port.return_value=None
        async with self.client.ws_connect('/ws'):
            await self.post()
            status=await self.wait_result()
            self.assertFalse(status['connected'] or status['cdp_open'])
            self.read.assert_not_called()
            self.get.assert_not_called()

    async def test_cancel_discards_slow_verification_and_duplicate_calls(self):
        started=threading.Event()
        release=threading.Event()
        def slow(*args,**kwargs):
            started.set()
            release.wait(4)
            return self.response
        self.get.side_effect=slow
        try:
            async with self.client.ws_connect('/ws'):
                await self.post()
                self.assertTrue(await asyncio.to_thread(started.wait,2))
                self.assertFalse((await self.post())['connected'])
                self.assertTrue((await self.read_json('catalog'))['locked'])
                self.assertEqual((await self.post('stop-retry'))['retry'],'stopped')
                release.set()
                await asyncio.sleep(.08)
                self.assertFalse((await self.read_json())['connected'])
                self.open.assert_called_once()
                self.get.assert_called_once()
        finally:
            release.set()
