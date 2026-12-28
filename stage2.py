"""Single, explicitly enabled follow-up of one verified public-course wish.
The semester window is from JNU's 2026-12-21 notice. Never infer a loss from absence.
"""
import asyncio
from contextlib import nullcontext
from datetime import datetime
import json
import re
import secrets
import threading
import time

import fusion
import jnu_auth
import scanner
import stage_results
import verification
from plan_guard import validate_plan

OPENS, ENDS = "2027-01-04 10:00:00", "2027-01-08 10:00:00"
OPEN, END = fusion.instant(OPENS), fusion.instant(ENDS)
ORIGINS = ("2026-12-28 10:00:00", "2026-12-29 10:00:00")
FIELDS = ("class_id", "course_number", "course_name", "teacher", "campus", "credit",
          "time_place", "exam_time", "is_major", "teaching_class_type")
LABELS = FIELDS[:4]
SEAT_INTERVAL = 1.0
RESULT_INTERVAL = 30.0


def phase_batch(student, target, now):
    """Type 02 is also used in stage one. Require the published dates and an open XGXK menu."""
    found = []
    for b in jnu_auth.get_selectable_batches(student):
        name="".join(str(b.get("name") or "").split())
        if (not b.get("code") or b["code"] == target["batch_code"] or b.get("typeCode") != "02"
                or not re.search(r"第[二2]阶段", name)
                or re.search("第[一三13]阶段|预选|重修|实验|体育|研究生|辅修|除珠海|不含珠海", name)
                or (re.search("石牌|深圳|番禺|华文|校区",name) and not re.search("珠海|全校|各校区|所有校区",name))
                or (b.get("campusName") and "珠海" not in b["campusName"])
                or scanner._flag(b.get("displayXGXK")) is not True
                or any(str(b[k]) != target["campus"] for k in ("campus","campusCode") if b.get(k))):
            continue
        begin, end = fusion.instant(b.get("beginTime")), fusion.instant(b.get("endTime"))
        if OPEN <= begin <= now < end <= END:
            found.append(b)
    return found[0] if len(found) == 1 else None


def _candidate(auth, cat, plan):
    if not auth or not cat or cat.get("demo") or not cat.get("complete") or not plan:
        return None
    if (auth.campus!="1" or cat["student"].get("code") != auth.student_code or cat["student"].get("campus") != auth.campus
            or plan.get("unresolved") or plan.get("missingFixed")):
        return None
    # The official result sync and the editable priority queue are independent.
    # A local first choice cannot prove registration or break a tie.
    registered = plan.get("registered")
    if not isinstance(registered,list) or not all(isinstance(cid,str) for cid in registered):
        return None
    ids = set(registered)
    fixed = [cat["courses"].get(cid) for cid in plan.get("fixed",[])]
    candidates = []
    for cid in ids:
        c = cat["courses"].get(cid)
        if (not c or c.get("class_id") != cid or c.get("batch_type") != "01"
                or c.get("teaching_class_type") != "XGXK" or c.get("campus") != auth.campus
                or c.get("has_test") is not False or c.get("variants") or not all(c.get(k) for k in LABELS)):
            continue
        batches = [b for b in cat["batches"] if b["code"] == c["batch_code"] and b["type_code"] == "01"]
        if len(batches) != 1 or batches[0].get("begin_time") not in ORIGINS:
            continue
        if any(row is None or _active_course(row,c) for row in fixed):
            return None
        candidates.append({k:c.get(k,"") for k in (*FIELDS,"batch_code","term")})
    return candidates[0] if len(candidates) == 1 else None


def _seats(auth, cid):
    reply = auth.browser_request("capacity", dict(teachingClassId=cid, capacitySuffix="",
                                                timestamp=str(int(time.time()*1000))), 6)
    if not isinstance(reply, dict) or str(reply.get("code","1")) != "1":
        raise ValueError("余量查询失败")
    data = reply.get("data", reply)
    if not isinstance(data, dict) or verification.class_id(data) not in ("", cid):
        raise ValueError("余量记录不匹配")
    def count(*keys):
        values = {str(data[k]) for k in keys if k in data}
        if len(values) != 1 or not next(iter(values)).isdecimal():
            raise ValueError("余量不明确")
        return int(values.pop())
    cap = count("classCapacity","capacity","krl")
    taken = count("numberOfSelected","selected","yxrs")
    if not cap or (scanner._flag(data.get("isFull")) is True and cap > taken):
        raise ValueError("余量数据矛盾")
    return max(0, cap-taken)


def _bound(auth, job):
    return bool(job and auth and job.get("owner") == fusion.owner(auth.student_code)
                and job["target"]["campus"] == auth.campus)


def _active_course(course, target):
    return (course.get("class_id") == target["class_id"]
            or course.get("course_number") == target["course_number"])


def retained_class(cat, row, current, target):
    """Allow a retained formal class to keep its original batch only on a full identity match."""
    cid = verification.class_id(row)
    course = cat["courses"].get(cid)
    source = verification._batch(row)
    return bool(course and not course.get("variants") and not _active_course(course,target)
                and course["batch_type"]=="02" and source and source not in (current,target["batch_code"])
                and course["batch_code"] in (source,current)
                and verification._field(row,"courseNumber","course_number")==course["course_number"]
                and verification.lab_id(row)==verification.lab_id(course)
                and str(row.get("chooseVolunteer") or "") in ("","0","-")
                and course.get("campus")==target["campus"]
                and course.get("has_test") in (False,"0",True,"1")
                and (course["has_test"] in (False,"0") or verification.lab_id(course)))


def _fixed(cat, rows, plan, target):
    """Include both the official roster and any additional fixed classes in the planner."""
    if plan.get("unresolved") or plan.get("missingFixed"):
        raise ValueError("仍有未核验的正式课程")
    fixed = set(plan.get("fixed", []))
    public = 0
    for row in rows:
        cid = verification.class_id(row)
        c = cat["courses"].get(cid)
        if (not c or _active_course(c,target) or c["course_number"] != verification._field(row,"courseNumber","course_number")
                or verification.lab_id(row) != verification.lab_id(c)):
            raise ValueError("正式课表与本轮目录不一致")
        public += c.get("teaching_class_type") == "XGXK"
        fixed.add(cid)
    if public >= 2:
        raise ValueError("通选课已达上限")
    return sorted(fixed)


def _check_course(auth, student, target, batch, cancel):
    """Read-only. The formal roster is always fetched after this check finishes."""
    cid = target["class_id"]
    candidate = dict(target,batch_code=batch,batch_type="02")
    course = scanner.refresh_targets(auth,student,{cid:candidate},cancel).get(cid)
    if (not course or any(course.get(k,"")!=target[k] for k in FIELDS)
            or course.get("batch_code")!=batch or course.get("batch_type")!="02"
            or course.get("has_test") is not False or course.get("variants")
            or (target["term"] and course.get("term") and target["term"]!=course["term"])):
        return None, "原班身份、老师、时间或学期有变化，请核对。"
    if (course.get("is_full") is True or course.get("can_select") not in ("1",True)
            or course.get("is_conflict") not in (False,"0") or course.get("review_reasons")
            or cancel.is_set() or not scanner.confirm_eligibility(auth,course)):
        return None, "当前满员、存在冲突或学校未明确允许，未提交。"
    return course, ""


class FollowUp:
    def __init__(self, path, ledger, now=None):
        self.path, self.ledger, self.now = path, ledger, now or time.time
        self.job = None
        # Never restore a fast poll from the on-disk "watching" label.
        self._loss = None
        self._probe_start = None
        self.phase, self.detail, self.checked = "off", "仅在启用后跟踪本班。", ""
        if path.is_file():
            try:
                job = json.loads(path.read_text(encoding="utf8"))
                if (job["opens_at"] == OPENS and job["ends_at"] == ENDS and type(job["enabled"]) is bool
                        and all(job["target"].get(k) for k in (*LABELS,"batch_code","campus"))
                        and job["revision"] and job["owner"]):
                    self.job = job
                    self.phase, self.detail = job["phase"], job["detail"]
                    self.checked = job.get("checked_at","")
            except (OSError, KeyError, ValueError, AttributeError, TypeError):
                self.job = None

    @property
    def enabled(self):
        return bool(self.job and self.job["enabled"])

    def active(self):
        return self.enabled and OPEN <= self.now() < END

    def target(self, auth):
        return self.job["target"] if _bound(auth,self.job) else None

    def protects(self, auth, course):
        return bool(self.target(auth) and (self.enabled or self.phase=="pending" or
                    (self.phase=="selected" and self.now()<END))
                    and _active_course(course, self.job["target"]))

    def _commit(self, job):
        scanner._atomic_write(self.path,json.dumps(job,ensure_ascii=False,allow_nan=False))
        self.job = job
        self.phase, self.detail, self.checked = job["phase"],job["detail"],job.get("checked_at","")

    def report(self, phase, detail, **changes):
        if phase not in ("watching","pending") or changes.get("enabled") is False:
            self._loss = None
        self.phase, self.detail = phase, detail
        self.checked = datetime.fromtimestamp(self.now(),jnu_auth.CN_TZ).strftime("%m-%d %H:%M:%S")
        if self.job and (changes or self.job["phase"] != phase or self.job["detail"] != detail):
            self._commit(dict(self.job,phase=phase,detail=detail,checked_at=self.checked,**changes))

    def status(self, auth, cat=None, plan=None):
        target = self.target(auth)
        if (target and not self.enabled and self.phase=="stopped" and self.now()<OPEN
                and target!=_candidate(auth,cat,plan)):
            # Stopping a job must not pin a withdrawn or replaced first-stage wish.
            target = None
        if target:
            if self.now()>=END and not self.enabled and self.phase!="pending" and not (
                    self.phase=="expired" and self.now()<END+86400):
                return None
            info = {k:target[k] for k in LABELS}
            return dict(info, enabled=self.enabled, phase=self.phase, detail=self.detail, checked_at=self.checked,
                        can_enable=not self.enabled and self.phase=="stopped" and self.now()<END,
                        opens_at=OPENS, ends_at=ENDS, revision=self.job["revision"])
        if self.enabled or self.now() >= OPEN:
            return None
        target = _candidate(auth,cat,plan)
        if not target:
            return None
        revision = fusion.owner(json.dumps([auth.student_code,target,plan.get("creditLimit")],sort_keys=True))
        info = {k:target[k] for k in LABELS}
        return dict(info,enabled=False,phase="off",detail="当前志愿已登记，尚未启用自动补选。",checked_at="",
                    can_enable=True, opens_at=OPENS, ends_at=ENDS,revision=revision)

    async def toggle(self, body, auth, cat, plan, *, valid=lambda:True):
        info = self.status(auth,cat,plan)
        if (not info or type(body.get("enabled")) is not bool
                or any(info[k] != body.get(k) for k in ("class_id","revision"))):
            raise ValueError("目标或账号已变更，请重新核对")
        nonce = secrets.token_hex(12)
        if not body["enabled"]:
            if not self.enabled:
                raise ValueError("当前没有待命任务")
            self.report("pending" if self.job.get("attempt") else "stopped",
                        "已停止自动补选，已发送的申请仍需核验。" if self.job.get("attempt") else "已停止自动补选。",
                        enabled=False, revision=nonce)
            return
        if not info["can_enable"] or self.ledger.rows(fusion.owner(auth.student_code)):
            raise ValueError("有待核验记录或此任务不能启用")
        resume = info["phase"]=="stopped"
        target = self.target(auth) if resume else _candidate(auth,cat,plan)
        if self.now() < OPEN:
            if target != _candidate(auth,cat,plan):
                raise ValueError("原志愿与当前方案不一致")
            rows = await asyncio.to_thread(verification.read_results,auth,target["batch_code"],"01")
            matches = [r for r in rows if verification.matches(r,target["batch_code"],target["class_id"],
                                                                 number=target["course_number"])]
            if (len(matches)!=1 or matches[0].get("teachingClassType")!="XGXK"
                    or str(matches[0].get("chooseVolunteer")) not in ("1","2","3")):
                raise ValueError("未核实该班的公选志愿，未启用")
        if not valid():
            raise ValueError("登录或工作台已切换，未启用")
        limit = self.job.get("limit") if resume else plan.get("creditLimit")
        self._commit(dict(enabled=True,phase="waiting",detail="已待命，第二阶段开放后核对正式课表与落选记录。",
                          target=target,owner=fusion.owner(auth.student_code),limit=limit,revision=nonce,
                          opens_at=OPENS, ends_at=ENDS, empty_first=bool(resume and self.job.get("empty_first"))))

    def expire(self):
        if self.enabled and self.now() >= END:
            self.report("expired","第二阶段已结束，不再申请。"+("之前的提交仍请核验。" if self.job.get("attempt") else ""),
                        enabled=False)

    def _decision(self, evidence):
        if evidence["state"] == "selected":
            attempted = self.job.get("attempt")
            cid = self.job["target"]["class_id"]
            if attempted and any(verification.matches(row,attempted,cid,number=self.job["target"]["course_number"])
                                 for row in evidence["rows"]):
                self.ledger.mark(self.job["owner"],attempted,cid,"confirmed",fusion.SELECTED)
            self.report("selected","正式课表已有同课，已停止补选。",enabled=False,attempt=None)
        elif self.job.get("attempt"):
            self.report("pending","已有一次申请，等待正式课表核验，只查询不重发。")
        elif evidence["state"] != "missed":
            self.report("blocked",evidence["detail"])
        else:
            return True
        return False

    def _recent_loss(self, auth, batch):
        if not self._loss or self.phase != "watching" or self.job.get("attempt"):
            return False
        account, revision, code, wall, started = self._loss
        return (auth is account and revision == self.job["revision"] and batch == code
                and 0 <= self.now()-wall < RESULT_INTERVAL
                and time.monotonic()-started < RESULT_INTERVAL)

    async def _probe(self, auth, cid):
        def read():
            return time.monotonic(), _seats(auth,cid)
        self._probe_start, left = await asyncio.to_thread(read)
        return left

    def _waiting_for_seat(self, left):
        if not left:
            self.report("watching","已确认落选，正在每秒检查原班余量。",
                        **({"empty_first":False} if self.job.get("empty_first") else {}))
            return True
        if self.job.get("empty_first"):
            self.report("watching","刚收到满员回复，等待新的空位变化。")
            return True
        return False

    async def check(self, auth, student, cat, plan, valid, *, lock=None):
        self.expire()
        target = self.target(auth)
        if not self.active() or not target or not valid():
            return RESULT_INTERVAL
        revision = self.job["revision"]
        def current():
            return self.active() and self.job["revision"] == revision and self.target(auth) == target and valid()
        self._probe_start = None
        try:
            b = phase_batch(student,target,self.now())
            left = None
            # Only an advisory, read-only capacity probe can run outside the
            # workbench lock. A free seat still requires fresh official results.
            if (b and self._recent_loss(auth,b["code"]) and verification.browser_transport(auth)
                    and student.get("code")==auth.student_code and str(student.get("campus"))==auth.campus):
                left = await self._probe(auth,target["class_id"])
                if not current():
                    return RESULT_INTERVAL
            if left is None or not self._waiting_for_seat(left):
                async with (lock if lock is not None else nullcontext()):
                    if not current():
                        return RESULT_INTERVAL
                    await self._check(auth,student,cat,plan or {},target,current,left)
            if self._probe_start is not None and self.phase=="watching" and current():
                # One worker, start-to-start timing. Never queue missed ticks.
                remaining = SEAT_INTERVAL - (time.monotonic()-self._probe_start)
                return remaining if remaining > 0 else SEAT_INTERVAL
        except (ValueError, verification.ResultError, TimeoutError, OSError, ConnectionError):
            if current():
                self.report("pending" if self.job.get("attempt") else "blocked",
                            "已提交，核验中断，只查结果不重发。" if self.job.get("attempt")
                            else "官网结果、资格或课表未核实，未提交，稍后自动复查。")
        return RESULT_INTERVAL

    async def _check(self, auth, student, cat, plan, target, ready, left):
        b = phase_batch(student,target,self.now())
        if (not b or not verification.browser_transport(auth)
                or student.get("code")!=auth.student_code or str(student.get("campus"))!=auth.campus):
            self.report("blocked","未核实第二阶段通选课轮次，请检查登录与开放时间。")
            return
        batch, cid, who = b["code"],target["class_id"],self.job["owner"]
        async def missed(notices=None):
            result = await asyncio.to_thread(stage_results.inspect_results,auth,batch,target,notices=notices)
            if ready() and self._decision(result):
                self._loss = (auth,self.job["revision"],batch,self.now(),time.monotonic())
                return result
        if left is None and not await missed():
            return
        if self.ledger.rows(who):
            self.report("blocked","存在其他待核验申请，暂停补选。")
            return
        if any(r["kind"]=="02" and (r["cid"]==cid or r["number"]==target["course_number"])
               for r in self.ledger.rows(who,"confirmed")):
            self.report("blocked","本地已有同课正选确认，请核对正式课表。")
            return
        if left is None:
            left = await self._probe(auth,cid)
            if not ready() or self._waiting_for_seat(left):
                return
        if (not cat or not cat.get("complete") or cat.get("filtered") or cat.get("demo")
                or not any(x["code"]==batch and x.get("type_code")=="02" for x in cat["batches"])):
            self.report("blocked","正在等待第二阶段完整课程目录，请保持工作台打开。")
            return
        # A released seat is a hint only. Overlap the two independent read-only
        # checks, then read the roster last so a manual selection wins the race.
        cancel = threading.Event()
        try:
            course_check, notices = await asyncio.gather(
                asyncio.to_thread(_check_course,auth,student,target,batch,cancel),
                asyncio.to_thread(stage_results.read_notices,auth,batch),
                return_exceptions=True)
        finally:
            cancel.set()
        if not ready():
            return
        for reply in (course_check,notices):
            if isinstance(reply,BaseException):
                raise reply
        final = await missed(notices)
        if not final:
            return
        course, problem = course_check
        if not course:
            self.report("blocked",problem)
            return
        checked = dict(cat,courses={**cat["courses"],cid:course})
        fixed = _fixed(checked,final["rows"],plan,target)
        for limit in {self.job.get("limit"),plan.get("creditLimit")}:
            validate_plan(checked,[[cid]],fixed,limit,live=True)
        start,stop = fusion.validate_session(auth,student,checked,[[cid]])[cid]
        if not ready() or not start <= self.now() < stop:
            return
        # Journal first. After a crash or lost reply, this automatic job is read-only.
        self.ledger.reserve(who,course)
        self.report("pending","已进入申请流程，正在核验，禁止重发。",attempt=batch)
        try:
            outcome=await fusion.send_one(None,auth,course,1)
        except Exception:
            outcome="uncertain"
        if outcome=="full" or outcome in fusion.REJECTIONS:
            reason=fusion.REJECTIONS.get(outcome,"明确满员")
            self.ledger.mark(who,batch,cid,"rejected",reason)
            if self.enabled:
                if outcome=="full":
                    self.report("watching","学校确认满员，等待下一次释放。",empty_first=True,attempt=None)
                else:
                    self.report("stopped",reason+"，已停止自动补选。",enabled=False,attempt=None)
            return
        if ready():
            await missed()
