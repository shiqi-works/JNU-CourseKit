"""Offline stopwatch for two local source trees. Only a fictional, already open batch."""
import asyncio, contextlib, importlib.util, json, logging, pathlib, statistics, sys, tempfile, time
from types import SimpleNamespace as NS
from unittest.mock import patch
from pathlib import Path

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root),str(root/'_deps')]
from tests.test_fusion import fixture, result, OPEN
import fusion

def load_original(folder):
    with patch.dict(sys.modules),patch.object(logging,'FileHandler',lambda *a,**k:logging.NullHandler()):
        for s in ('jnu_auth','snatcher','scanner','courses_config'):
            sys.modules.pop(s,None)
        sys.path.insert(0,str(folder))
        try:
            spec=importlib.util.spec_from_file_location('gy_fixture',folder/'workbench_server.py')
            orig=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(orig)
        finally:
            sys.path.pop(0)
    orig.logger.disabled=True
    orig.jnu_auth.get_selectable_batches=lambda _: [{'code':'R','typeCode':'02'}]
    return orig

async def measure(gy,tmp,iteration,original):
    student,cat=fixture()
    ids=['001','003','006']
    cat['courses']['006']=dict(cat['courses']['003'],class_id='006',course_number='99',
        time_place='1-16周 星期五 第5节-第6节')
    groups=[[cid] for cid in ids]
    auth=NS(student_code=student['code'],campus='1',build_headers=lambda *a:{})
    calls=[]
    events=[]
    def read(*a):
        time.sleep(.08)
        return [result(cid) for cid in ids]
    class Response:
        status=200
        async def text(self):
            await asyncio.sleep(.08)
            return '{"code":"1"}'
    class FakeSession:
        def post(self,url,**k):
            if 'addParam' in k['data']:
                calls.append((time.perf_counter_ns()-t0)/1e6)
            return contextlib.nullcontext(Response())
    async def push(obj): events.append(obj)
    ws=NS(send_json=push)
    ledger=fusion.Ledger(tmp/f'trial_{iteration}.sqlite3')
    gy.jnu_auth.fetch_selected_courses=read
    fake=NS(ClientSession=lambda **k:contextlib.nullcontext(FakeSession()),TCPConnector=lambda **k:None,ClientTimeout=lambda **k:None)
    gy.aiohttp=fake
    with patch.object(fusion,'aiohttp',fake),ledger.active():
        t0=time.perf_counter_ns()
        if original:
            await gy.run_live_snatch(ws,NS(auth=auth,student_data=student),groups,cat['courses'],{},{'mode':'live_now'})
        else:
            await fusion.execute(ws,auth,student,cat,dict(groups=groups,confirm_live=True,options={'mode':'live_now'}),
                                 ledger,reader=read,now=lambda:fusion.instant(OPEN)+5)
        elapsed=(time.perf_counter_ns()-t0)/1e6
    assert len(calls)==3 and set(next(e['class_ids'] for e in events if e['type']=='verified'))==set(ids)
    return [round(x,3) for x in calls+[elapsed]]

async def compare():
    def offline(action,args):
        if action in ('socket.connect','socket.getaddrinfo'):raise PermissionError('no network')
    sys.addaudithook(offline)
    source=Path(sys.argv[1]) if len(sys.argv)>1 else root.parent/'CourseGY'
    gy=load_original(source)
    with tempfile.TemporaryDirectory() as folder:
        data={'CourseGY':[],'Fusion':[]}
        for i in range(21):
            for original in ([True,False] if i%2==0 else [False,True]):
                times=await measure(gy,Path(folder),i,original)
                if i: data['CourseGY' if original else 'Fusion'].append(times)
    summary={key:[round(statistics.median(a),2) for a in zip(*rows)] for key,rows in data.items()}
    print(json.dumps(dict(median_ms=summary,observations=data),indent=2))
if __name__=='__main__':
    asyncio.run(compare())
