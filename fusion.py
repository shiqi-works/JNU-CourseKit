"""One writer, one try per candidate. A local journal is committed before any write."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import threading
import time
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

import aiohttp

import jnu_auth
import scanner
from plan_guard import lab_id, validate_plan
from verification import browser_transport, read_results, matches, ResultError

PENDING = '待核验'
SELECTED = '已核实选中'
WISH = '志愿已登记'


def owner(code):
    return hashlib.sha256(str(code).encode()).hexdigest()


def instant(value):
    try:
        dt = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        return (dt if dt.tzinfo else dt.replace(tzinfo=jnu_auth.CN_TZ)).timestamp()
    except (ValueError, TypeError, OverflowError):
        raise ValueError('无法确定批次开放或结束时间，请刷新目录') from None


def validate_session(auth, student, catalog, groups):
    if not auth or not student or not getattr(auth, 'student_code', ''):
        raise ValueError('请先在独立窗口手动登录并验证')
    if catalog.get('demo') or catalog.get('complete') is False:
        raise ValueError('示例或不完整目录不能用于正式选课')
    account = str(auth.student_code)
    campus = str(student.get('campus') or '')
    if not campus or campus != str(auth.campus) or str(student.get('code') or '') != account:
        raise ValueError('当前账号或校区无法核实，请重新登录')
    profile = catalog.get('student', {})
    if str(profile.get('code') or '') != account or str(profile.get('campus') or '') != campus:
        raise ValueError('当前账号、校区和课程目录不一致，请重新读取目录')
    if getattr(auth, 'offset', None) is not None and abs(auth.offset) >= 2:
        raise ValueError('本机时间与教务时间偏差较大，请同步系统时间后重新验证')
    fresh = jnu_auth.get_selectable_batches(student)
    windows = {}
    for group in groups:
        for cid in group:
            row = catalog['courses'][cid]
            batch = row['batch_code']
            found = [b for b in fresh if str(b.get('code')) == batch]
            orig = [b for b in catalog['batches'] if b['code'] == batch]
            if len(found) != 1 or len(orig) != 1:
                raise ValueError('批次不可用或不唯一，请刷新目录')
            b, old = found[0], orig[0]
            kind = str(b.get('typeCode') or '')
            if kind not in ('01', '02') or kind != row['batch_type'] or kind != old['type_code']:
                raise ValueError('批次类型变化或缺失，请刷新目录')
            if str(row['campus']) != campus or any(
                    b.get(key) and str(b[key]) != campus for key in ('campus','campusCode')):
                raise ValueError('校区不匹配，停止操作')
            term=scanner._term(b) or scanner._term(student)
            if term and row.get('term') and term!=row['term']:
                raise ValueError('批次学期变化，请重新读取目录')
            major = str(row.get('is_major', ''))
            if major not in ('0','1') or any(v is not None and str(v) not in ('',major)
                    for v in (b.get('isMajor'), student.get('isMajor'))):
                raise ValueError('主辅修标记不明确，请在学校页面核对')
            start, end = instant(b.get('beginTime')), instant(b.get('endTime'))
            if (start >= end or start != instant(old.get('begin_time'))
                    or end != instant(old.get('end_time'))):
                raise ValueError('实际批次与目录时间不一致，请重新读取目录')
            windows[cid] = (start, end)
    return windows


class Ledger:
    """No session secrets; one SQLite transaction per state change. Pending survives crashes."""
    def __init__(self, path):
        self.path = Path(path)
        self.connection = None
        with closing(self.db()) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                account TEXT, batch TEXT, kind TEXT, number TEXT, cid TEXT, lab TEXT,
                name TEXT, state TEXT, reason TEXT, created REAL, checked REAL DEFAULT 0,
                PRIMARY KEY(account,batch,cid))""")

    def db(self):
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def active(self):
        # Keep the file open for the workbench lifetime. Every write still commits
        # with synchronous=FULL before dispatch, including the first candidate.
        with closing(self.db()) as db:
            db.execute('PRAGMA journal_mode=WAL').fetchone()
            db.execute('PRAGMA synchronous=FULL')
            self.connection=db
            try:
                yield self
            finally:
                self.connection=None

    @contextmanager
    def transaction(self):
        if self.connection is None:
            with closing(self.db()) as db, db:
                yield db
        else:
            with self.connection as db:
                yield db

    def rows(self, who, state='pending'):
        with self.transaction() as db:
            return [dict(r) for r in db.execute(
                'SELECT * FROM events WHERE account=? AND state=? ORDER BY created', (who, state))]

    def reserve(self, who, c):
        with self.transaction() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("""SELECT 1 FROM events WHERE account=? AND
                (number=? OR cid=?) AND (state='pending' OR (batch=? AND state='confirmed'))""",
                (who,c['course_number'],c['class_id'],c['batch_code'])).fetchone():
                raise ValueError('同一课程已确认或仍待核验，不会再次提交')
            db.execute("""INSERT OR REPLACE INTO events VALUES (?,?,?,?,?,?,?,'pending',?,?,0)""",
                       (who,c['batch_code'],c['batch_type'],c['course_number'],c['class_id'],
                        lab_id(c),c['course_name'],'可能在提交途中中断，请只读复查',time.time()))
            db.commit()

    def mark(self, who, batch, cid, state, reason, checked=0):
        with self.transaction() as db:
            db.execute("""UPDATE events SET state=?,reason=?,checked=?
                WHERE account=? AND batch=? AND cid=? AND state='pending'""",
                (state,reason,checked,who,batch,cid))

    @staticmethod
    def releasable(item):
        return item['checked'] >= item['created'] + 60 and 0 <= time.time()-item['checked'] < 120

    def describe(self, who):
        return [dict(cid=r['cid'],name=r['name'],reason=r['reason'],can_release=self.releasable(r))
                for r in self.rows(who)]

    def release(self, who, cid):
        found = [r for r in self.rows(who) if r['cid'] == cid]
        if len(found)!=1 or not self.releasable(found[0]):
            raise ValueError('至少一分钟后重新完整核验，并到官网确认未选中')
        self.mark(who, found[0]['batch'],cid,'released','本人确认官网未选中，已解除待核验')


async def reconcile(auth, ledger, reader=None):
    """One complete result query per batch. Only exact matches may become successful."""
    who = owner(auth.student_code)
    cache, official, wishes, errors = {}, [], [], []
    for r in ledger.rows(who):
        key=(r['batch'],r['kind'])
        if key not in cache:
            try:
                cache[key]=await asyncio.to_thread(reader or read_results,auth,*key)
            except Exception:
                cache[key]=None
                errors.append('未能取得完整结果，请重新验证登录后复查')
        rows=cache[key]
        hit = rows is not None and any(matches(x,key[0],r['cid'],r['lab'],number=r['number']) for x in rows)
        if hit:
            (wishes if r['kind']=='01' else official).append(r['cid'])
            ledger.mark(who,key[0],r['cid'],'confirmed',WISH if r['kind']=='01' else SELECTED)
        elif rows is None:
            ledger.mark(who,key[0],r['cid'],'pending','查询未完成，请稍后复查')
        else:
            # A mismatching lab is not evidence that the lecture was not selected.
            mismatch = any(str(x.get('teachingClassID') or x.get('teachingClassId') or x.get('class_id'))==r['cid']
                           for x in rows)
            ledger.mark(who,key[0],r['cid'],'pending',
                        '课程号或实验班与结果不符，请到官网核对' if mismatch else '当前结果未见目标班，请稍后复查',
                        0 if mismatch else time.time())
    return dict(items=ledger.describe(who),verified=official,wishes=wishes,error='；'.join(set(errors)))


REJECTIONS = {
    'conflict': '教务提示课程或考试冲突，请核对已选课表',
    'credits': '教务提示学分额度不足，请核对本人上限',
    'login': '登录失效或无权限，请本人重新验证',
    'limited': '教务限制请求频率，已停止提交',
    'closed': '教务提示批次尚未开放或已结束',
    'rejected': '选课条件或资格未通过，请到官网核对',
}


def verdict(code, text):
    """Known negatives first. A message alone cannot establish success."""
    msg=''.join(str(text or '').split())
    if code in ('302','401','403') or any(x in msg for x in ('未登录','登录失效','无权')):
        return 'login'
    if code=='429' or any(x in msg for x in ('频繁','限流')):
        return 'limited'
    if '冲突' in msg:
        return 'conflict'
    if any(x in msg for x in ('超出学分','学分上限','超过学分')):
        return 'credits'
    if any(x in msg for x in ('未开始','未开放','不在选课','选课已结束')):
        return 'closed'
    if any(x in msg for x in ('不符合','不满足','先修','限制','不可选','不能选','不允许','禁止')):
        return 'rejected'
    if any(x in msg for x in ('已选','已经选','重复选','已存在','处理中','未处理完','超时','未知')):
        return 'uncertain'
    if code in ('0','-1') and any(x in msg for x in ('已满','满员','无余量','超出容量')):
        return 'full'
    return 'uncertain'


async def send_one(session, auth, course, wish):
    """Keep CourseGY's single asynchronous form submission. Never replay an uncertain write."""
    kind=course['batch_type']
    category=course['teaching_class_type']
    form=dict(operationType='1',studentCode=auth.student_code,electiveBatchCode=course['batch_code'],
              teachingClassId=course['class_id'],isMajor=str(course['is_major']),campus=course['campus'],
              teachingClassType='QXKC' if category=='FLQXKC' else category)
    if kind=='01':
        form['chooseVolunteer']=str(wish)
    if lab_id(course):
        form['testTeachingClassID']=lab_id(course)
    async def post(name, data):
        if request is not None:
            try:
                body=await asyncio.to_thread(request, name+'.do', data, 6)
            except Exception:
                # A disconnected tab may have already submitted. Never replay.
                return '', ''
            if not isinstance(body, dict) or body.get('loginURL'):
                return '', ''
            return str(body.get('code','')),str(body.get('msg',''))
        async with session.post(f'{jnu_auth.BASE_URL}/elective/{name}.do', data=data,
                                headers=auth.build_headers(kind),allow_redirects=False,
                                timeout=aiohttp.ClientTimeout(total=6)) as response:
            if response.status != 200:
                return '', ''
            body=json.loads(await response.text())
            return str(body.get('code','')),str(body.get('msg',''))
    try:
        request=browser_transport(auth)
        code, msg=await post('volunteer',{'addParam':json.dumps({'data':form},separators=(',',':'))})
        if code != '1':
            return verdict(code,msg)
        # A queue status is not a class-level confirmation. It only frees the serial queue.
        async with asyncio.timeout(8):
            for wait in (.05,.25,.5,1,2,3):
                await asyncio.sleep(wait)
                code,msg=await post('studentstatus',{'studentCode':auth.student_code})
                if code=='1':
                    return 'accepted'
                if code=='-1':
                    return verdict(code,msg)
                if code not in ('0','2'):
                    break
    except (OSError,TimeoutError,aiohttp.ClientError,ValueError,AttributeError):
        pass
    return 'uncertain'


async def _verify_at_open(ws, auth, catalog, groups, fixed, limit, refresh, now):
    """After opening, read every confirmed primary/backup and re-run the full live guard."""
    await ws.send_json(dict(type='log',phase='checking',text='已到开放时间，正在只读复核账号和主备班资格'))
    student=await refresh()
    if not student:
        raise ValueError('开选时登录失效，未提交，请重新验证')
    windows=validate_session(auth,student,catalog,groups)
    if not all(begin<=now()<end for begin,end in windows.values()):
        raise ValueError('当前已不在确认的选课时段内，未提交')
    targets={cid:catalog['courses'][cid] for cid in windows}
    cancelled=threading.Event()
    try:
        latest=await asyncio.to_thread(scanner.refresh_targets,auth,student,targets,cancelled)
    finally:
        # Cancelling to_thread cannot stop an in-flight read. Prevent further pages.
        cancelled.set()
    for cid,old in targets.items():
        current=latest.get(cid)
        fields=('class_id','course_number','course_name','teacher','campus','term','credit',
                'batch_code','batch_type','teaching_class_type','is_major','has_test',
                'test_class_id','test_class_ids','time_place','exam_time')
        if not current or any(current.get(k)!=old.get(k) for k in fields):
            raise ValueError(f'教学班 {cid} 的信息已变动，未提交，请更新目录后重新确认')
    checked=dict(catalog,courses={**catalog['courses'],**latest})
    validate_plan(checked,groups,fixed,limit,live=True)
    windows=validate_session(auth,student,checked,groups)
    if not all(begin<=now()<end for begin,end in windows.values()):
        raise ValueError('核对期间已超出选课时段，未提交')
    await ws.send_json(dict(type='log',text='主备班信息一致，学校已明确允许选课'))
    return checked['courses'],windows


async def execute(ws, auth, student, catalog, payload, ledger, *, sender=None, reader=None,
                  refresh=None, now=time.time, sleep=asyncio.sleep):
    """Run a confirmed plan once. The caller owns the whole-workbench execution lock."""
    if payload.get('confirm_live') is not True:
        raise ValueError('尚未确认正式选课')
    groups=payload['groups']
    options=payload.get('options') or {}
    mode=options.get('mode')
    if mode not in ('live_now','live_arm','live_general','live_single'):
        raise ValueError('操作类型不明')
    if mode=='live_single' and (len(groups)!=1 or len(groups[0])!=1):
        raise ValueError('单班操作只能包含一个教学班')
    courses=catalog['courses']
    fixed,limit=payload.get('fixed',[]),payload.get('credit_limit')
    deferred=validate_plan(catalog,groups,fixed,limit,live=True,arming=mode=='live_arm')
    windows=validate_session(auth, student, catalog, groups)
    who=owner(auth.student_code)
    if ledger.rows(who):
        raise ValueError('上一次提交尚待核验，先只读复查，未重发')
    confirmed=ledger.rows(who,'confirmed')
    wishes=payload.get('wishes',{})
    if not isinstance(wishes,dict):
        raise ValueError('志愿数据格式错误')
    for group in groups:
        for cid in group:
            c=courses[cid]
            if any(rec['batch']==c['batch_code'] and
                   (rec['number']==c['course_number'] or rec['cid']==cid) for rec in confirmed):
                raise ValueError('同一课程已确认或仍待核验，不会再次提交')
            if mode=='live_general' and c['batch_type']!='01':
                raise ValueError('预选模式只接受志愿批次')
            if c['batch_type']=='01' and str(wishes.get(cid,1)) not in ('1','2','3'):
                raise ValueError('志愿顺序不正确')
    start=min(windows[g[0]][0] for g in groups)
    if deferred:
        if any(begin!=start for begin,_ in windows.values()):
            raise ValueError('需开选复核的主备班必须同时开放，请按开放时间分开安排')
        if start<=now() or not refresh:
            raise ValueError('目录未明确允许选课，当前无法预挂，请更新目录后再核对')
    if mode=='live_arm' and (deferred or start > now()):
        text='已待命，开放后先复核资格，全部通过才提交' if deferred else '按教务目录时间待命，开放前不提交'
        await ws.send_json(dict(type='log',text=text))
        # Revalidate once while waiting, outside the opening-time critical path.
        if not deferred and refresh and start-now()>15:
            await sleep(start-now()-12)
            fresh=await refresh()
            if not fresh:
                raise ValueError('登录已失效，请重新验证')
            windows=validate_session(auth,fresh,catalog,groups)
        while (remaining:=start-now())>0:
            await sleep(min(remaining,1))
        if deferred:
            courses,windows=await _verify_at_open(ws,auth,catalog,groups,fixed,limit,refresh,now)
    began=time.monotonic()
    submitted={}
    async def step(group,cid,rank,phase,detail=''):
        await ws.send_json(dict(type='step',group=group[0],cid=cid,rank=rank,phase=phase,
                           detail=detail,live=True,attempts=int(cid in submitted),
                           ms=round((time.monotonic()-began)*1000)))
    stop=False
    transport = nullcontext() if browser_transport(auth) is not None else aiohttp.ClientSession()
    async with transport as session:
        for g in groups:
            if stop:
                break
            for rank,cid in enumerate(g,1):
                begin,end=windows[cid]
                if not begin <= now() < end:
                    await step(g,cid,rank,'未提交','该批次未开放或已截止，请分批安排')
                    break
                c=courses[cid]
                if c.get('eligibility_source')=='canchoose' and not deferred:
                    allowed=await asyncio.to_thread(scanner.confirm_eligibility,auth,c)
                    if not allowed or not begin<=now()<end:
                        await step(g,cid,rank,'未提交','官网资格复核未通过或轮次已结束，请更新目录后核对')
                        stop=True
                        break
                if getattr(ws,'closed',False) is True:
                    raise asyncio.CancelledError
                ledger.reserve(who,c)
                submitted[cid]=(g,rank)
                try:
                    outcome=await (sender or send_one)(session,auth,c,wishes.get(cid,1))
                except Exception:
                    outcome='uncertain'
                if outcome in REJECTIONS or outcome=='full':
                    reason=REJECTIONS.get(outcome,'明确满员')
                    ledger.mark(who,c['batch_code'],cid,'rejected',reason)
                    if outcome=='full' and rank<len(g):
                        await step(g,cid,rank,'满员切备选','该教学班明确满员')
                        continue
                    await step(g,cid,rank,'已拒绝',reason)
                    if outcome!='full':
                        stop=True
                    break
                await step(g,cid,rank,PENDING,'等待官方记录' if outcome=='accepted' else '响应不确定，停止后续提交并复查')
                if outcome!='accepted':
                    stop=True
                break
    report=await reconcile(auth,ledger,reader)
    for cid in report['verified']+report['wishes']:
        if cid in submitted:
            g,rank=submitted[cid]
            await step(g,cid,rank,WISH if cid in report['wishes'] else SELECTED)
    await ws.send_json(dict(type='verified',class_ids=report['verified'],wish_ids=report['wishes'],
                            pending_ids=[r['cid'] for r in report['items']]))
    await ws.send_json(dict(type='done',live=True,ms=round((time.monotonic()-began)*1000)))
