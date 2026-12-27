/* Restart the workbench twice with the same temporary Edge profile. All school traffic is mocked. */
'use strict'
const fs=require('node:fs'),os=require('node:os'),path=require('node:path')
const {chromium}=require('playwright')
const {promisify}=require('node:util')
const run=promisify(require('node:child_process').execFile)
const assert=require('node:assert/strict')
const root=path.resolve(__dirname,'..')
const temp=fs.mkdtempSync(path.join(process.env.JNU_QA_DIR||os.tmpdir(),'restore-'))
const worker=String.raw`
import sys
sys.path[:0]=['.','_deps']
def guard(event,args):
    if event in ('socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):
        addr=args[0] if event.startswith('socket.get') else args[1]
        host=addr[0] if isinstance(addr,tuple) else addr
        if host not in ('127.0.0.1','::1','localhost'):
            raise PermissionError('test must stay offline')
    if event=='subprocess.Popen':
        raise AssertionError('must not open a new browser')
sys.addaudithook(guard)
import asyncio, pathlib, json
from aiohttp.test_utils import TestClient,TestServer
from unittest.mock import Mock
from tests.test_fusion import fixture
import workbench_server as wb
import jnu_auth as auth
base=pathlib.Path(sys.argv[1])
auth.__file__=str(base/'jnu_auth.py')
auth.find_browser_executable=lambda:'msedge.exe'
assert auth.has_login_profile()
assert auth.existing_login_port()
mode=sys.argv[2]
student,catalog=fixture()
cat=base/'catalog.json'
cat.write_text(json.dumps(catalog),encoding='utf8')
auth.try_extract_from_cdp=Mock(return_value=auth.AuthContext('fake','fake',student_code='FICTITIOUS'))
response=Mock(status_code=200,headers={},text='{}')
response.json.return_value={'code':1,'data':student}
auth.requests.get=Mock(return_value=response)
async def check():
    app=wb.create_app(base/'plan.json',cat)
    async with TestClient(TestServer(app)) as client:
        async def read(url):
            async with client.get('/api/'+url) as r:
                assert r.status==200
                return await r.json()
        assert (await read('auth/status'))['restore']=='available'
        assert (await read('catalog'))['locked']
        async with client.ws_connect('/ws'):
            headers={'Origin':str(client.make_url('/')).rstrip('/')}
            async with client.post('/api/auth/restore',json={},headers=headers) as r:
                assert r.status==200
            for _ in range(80):
                result=await read('auth/status')
                if result['restore']!='checking':
                    break
                await asyncio.sleep(.1)
            if mode=='course':
                assert result['connected'] and result['restore']=='none',result['restore']
                assert not (await read('catalog'))['locked']
                auth.requests.get.assert_called_once()
                assert auth.requests.get.call_args.kwargs['allow_redirects'] is False
            else:
                assert not result['connected'] and result['restore']=='login',result['restore']
                assert (await read('catalog'))['locked']
                auth.try_extract_from_cdp.assert_not_called()
                auth.requests.get.assert_not_called()
asyncio.run(check())
`
async function main(){
  const dataDir=path.join(temp,'.browser_profile_edge')
  const ctx=await chromium.launchPersistentContext(dataDir,{
    channel:'msedge',headless:true,serviceWorkers:'block',
    proxy:{server:'http://127.0.0.1:1'},
    args:['--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--disable-background-networking','--disable-sync','--no-first-run']
  })
  try{
    const course='https://jwxk.jnu.edu.cn/xsxkapp/fixture'
    const login='https://icas.jnu.edu.cn/cas/login'
    const docs=[]
    await ctx.route('**/*',r=>{
      const req=r.request()
      if(req.method()!=='GET'||req.resourceType()!=='document'||![course,login].includes(req.url()))return r.abort()
      docs.push(req.url())
      return r.fulfill({status:200,contentType:'text/html',body:'<!doctype html><link rel="icon" href="data:,">'+
        (req.url()===course?'<title>test</title><h1>course</h1>':'<title>test</title><input type="password">')})
    })
    const page=ctx.pages()[0]||await ctx.newPage()
    await page.goto(course)
    for(const mode of ['course','course','login']){
      if(mode==='login')await page.goto(login)
      await run('python',['-I','-B','-c',worker,temp,mode],{cwd:root,timeout:17000,windowsHide:true})
      assert.equal(ctx.pages().length,1)
      assert.deepEqual(docs,mode==='login'?[course,login]:[course])
      console.log('PASS fresh service attached to same isolated Edge tab, simulated state',mode)
    }
  }finally{await ctx.close()}
}
main().catch(e=>{console.error(e.stderr||e.message);process.exitCode=1})
