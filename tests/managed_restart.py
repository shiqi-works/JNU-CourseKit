"""A synthetic session on localhost only. Test Edge persistence without a university account."""
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from aiohttp import web
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root),str(root/'vendor'),str(root/'_deps')]
from playwright.async_api import async_playwright
import workbench_server as wb

async def test():
    async def landing(request):
        result=web.Response(text='active' if request.cookies.get('fixture')=='ok' else 'fresh')
        if request.path=='/start':
            result.set_cookie('fixture','ok',httponly=True)
        return result
    app=web.Application()
    app.router.add_get('/start',landing)
    app.router.add_get('/check',landing)
    runner=web.AppRunner(app)
    await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',0)
    await site.start()
    url='http://127.0.0.1:'+str(runner.addresses[0][1])
    try:
        async with async_playwright() as pw:
            for restore in [False,True]:
                args=['--disable-background-mode']
                if restore:
                    args.append('--restore-last-session')
                with TemporaryDirectory(prefix='CourseKit-Fixture-') as folder:
                    async def fresh():
                        ctx=await pw.chromium.launch_persistent_context(folder,
                            executable_path=wb._edge_path(),headless=True,chromium_sandbox=True,args=args,timeout=20000)
                        page=await ctx.new_page()
                        for p in ctx.pages:
                            if p!=page: await p.close()
                        return ctx,page
                    first,page=await fresh()
                    await page.goto(url+'/start')
                    await page.goto(url+'/check')
                    assert (await page.inner_text('body'))=='active'
                    await page.goto('about:blank')
                    await first.close()
                    second,page=await fresh()
                    await page.goto(url+'/check')
                    result=await page.inner_text('body')
                    print('Native restore flag:',restore,'Local mock session survived:',result=='active',flush=True)
                    await second.close()
    finally:
        await runner.cleanup()
if __name__=='__main__':
    asyncio.run(test())
