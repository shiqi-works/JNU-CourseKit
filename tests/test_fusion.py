"""执行链离线回归。所有课程、时间、批次和响应均为虚构数据。"""
import asyncio
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import fusion


OPEN = "2031-03-03 10:00:00"
CLOSE = "2031-03-03 11:00:00"


class Clock:
    def __init__(self):
        self.t = fusion.instant(OPEN)

    def time(self):
        return self.t

    monotonic = time

    async def sleep(self, seconds):
        if seconds < 0:
            raise ValueError("等待时间不可为负数")
        self.t += seconds


def fixture():
    courses, batches, fresh = {}, [], []
    for batch, kind in [("R", "02"), ("V", "01")]:
        batches.append(dict(code=batch, type_code=kind, begin_time=OPEN, end_time=CLOSE,
                            campus="1", term="2031-S"))
        fresh.append(dict(code=batch, typeCode=kind, beginTime=OPEN, endTime=CLOSE,
                          campus="1", isMajor="1", canSelect="1"))
    for cid, number, day in [
        ("001", "01", "一"), ("002", "01", "二"), ("003", "02", "三"),
        ("004", "03", "四"), ("005", "04", "五"),
    ]:
        wish = cid == "004"
        courses[cid] = dict(
            class_id=cid, course_number=number, course_name="虚构课" + number,
            credit="2.5", time_place=f"1-16周 星期{day} 第3节-第4节", term="2031-S",
            campus="1", is_major="1", is_conflict=False, can_select="1",
            batch_code="V" if wish else "R", batch_type="01" if wish else "02",
            teaching_class_type="XGXK" if wish else "FANKC", has_test=cid == "005",
        )
    courses["005"].update(test_class_id="L1", test_class_ids=["L1", "L2"])
    student = dict(code="FICTITIOUS", campus="1", isMajor="1", electiveBatchList=fresh)
    catalog = dict(student=dict(code=student["code"], campus="1"),
                   complete=True, courses=courses, batches=batches)
    return student, catalog


def result(cid, batch="R", lab=""):
    return dict(teachingClassID=cid, electiveBatchCode=batch, testTeachingClassId=lab)


class FusionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = Clock()
        self.enterContext(patch.object(fusion, "time", self.clock))
        # 即使后续重构时漏传测试替身，也不允许访问网络。
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.enterContext(patch("fusion.aiohttp.ClientSession", return_value=nullcontext(object())))
        self.enterContext(patch("fusion.send_one", side_effect=AssertionError))
        self.enterContext(patch("fusion.read_results", side_effect=AssertionError))
        tmp = self.enterContext(TemporaryDirectory())
        self.path = Path(tmp, "test.sqlite3")
        self.ledger = fusion.Ledger(self.path)
        self.student, self.catalog = fixture()
        self.courses = self.catalog["courses"]
        self.auth = SimpleNamespace(student_code=self.student["code"], campus="1", offset=0)
        self.who = fusion.owner(self.auth.student_code)
        self.reader = Mock(return_value=[])
        self.sent = []
        self.outcomes = {}
        self.events = []
        self.ws = SimpleNamespace(send_json=AsyncMock(side_effect=self.events.append))

    async def send(self, _session, _auth, course, wish):
        cid = course["class_id"]
        self.sent.append((cid, wish, self.clock.time()))
        outcome = self.outcomes.get(cid, "accepted")
        if isinstance(outcome, BaseException):
            raise outcome
        self.clock.t += 0.125
        return outcome

    async def execute(self, groups=None, mode="live_now", refresh=None, **opts):
        payload = dict(groups=groups if groups is not None else [["001", "002"]],
                       options={"mode": mode}, confirm_live=True, credit_limit=12)
        payload.update(opts)
        await fusion.execute(self.ws, self.auth, self.student, self.catalog, payload,
                             self.ledger, sender=self.send, reader=self.reader, refresh=refresh,
                             now=self.clock.time, sleep=self.clock.sleep)

    @property
    def attempts(self):
        return [item[0] for item in self.sent]

    def summary(self):
        return next(e for e in reversed(self.events) if e["type"] == "verified")

    def test_verdict_never_confuses_conflict_or_duplicate_with_success(self):
        for code, text, expected in [
            ("-1", "选课不成功，上课时间冲突", "conflict"),
            ("-1", "与已选课程冲突", "conflict"),
            ("0", "学分上限，部分班级已满", "credits"),
            ("429", "名额已满", "limited"),
            ("0", "尚未开放", "closed"),
            ("401", "已选", "login"),
            ("0", "不满足先修条件", "rejected"),
            ("-1", "已经选过该课程", "uncertain"),
            ("0", "已满，上一请求未处理完", "uncertain"),
            ("-1", "教学班已满", "full"),
            ("1", "成功", "uncertain"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(fusion.verdict(code, text), expected)

    async def test_confirmation_must_be_explicit(self):
        for confirm in [False, "true", 1]:
            with self.subTest(confirm=confirm), self.assertRaises(ValueError):
                await self.execute(confirm_live=confirm)
        self.assertFalse(self.sent)

    async def test_primary_confirmed_precludes_backup_even_in_later_task(self):
        self.reader.return_value = [result("001")]
        await self.execute()
        self.assertEqual(self.summary()["class_ids"], ["001"])
        self.assertEqual(self.summary()["pending_ids"], [])
        self.ledger = fusion.Ledger(self.path)
        with self.assertRaises(ValueError):
            await self.execute([["002"]])
        self.assertEqual(self.attempts, ["001"])

    async def test_confirmed_duplicate_in_last_group_blocks_whole_plan_before_first_send(self):
        self.reader.return_value = [result("001")]
        await self.execute([["001"]])
        self.ledger = fusion.Ledger(self.path)
        with self.assertRaises(ValueError):
            await self.execute([["003"], ["002"]])
        self.assertEqual(self.attempts, ["001"])
        self.assertFalse(self.ledger.rows(self.who))

    async def test_full_allows_only_next_candidate(self):
        self.outcomes["001"] = "full"
        self.reader.return_value = [result("002")]
        await self.execute()
        self.assertEqual(self.attempts, ["001", "002"])
        self.assertEqual(self.summary()["class_ids"], ["002"])
        self.assertEqual([r["cid"] for r in self.ledger.rows(self.who, "rejected")], ["001"])
        self.assertEqual(self.events[-1]["ms"], 250)

    async def test_negative_stops_later_groups_and_does_not_fall_back(self):
        self.outcomes["001"] = fusion.verdict("-1", "时间冲突")
        await self.execute([["001", "002"], ["003"]])
        self.assertIn("冲突",self.events[0]["detail"])
        self.assertEqual(self.attempts, ["001"])
        self.assertFalse(self.summary()["class_ids"])
        self.assertFalse(self.summary()["pending_ids"])

    async def test_timeout_does_not_resubmit_even_on_restart(self):
        self.outcomes["001"] = TimeoutError("SYNTHETIC-SECRET")
        await self.execute([["001", "002"], ["003"]])
        self.assertEqual(self.summary()["pending_ids"], ["001"])
        self.assertNotIn("SYNTHETIC-SECRET", repr(self.events))
        self.ledger = fusion.Ledger(self.path)
        with self.assertRaises(ValueError):
            await self.execute([["002"]])
        self.reader.return_value = [result("001")]
        report = await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.assertEqual(report["verified"], ["001"])
        self.assertEqual(self.attempts, ["001"])

    async def test_cancel_during_send_leaves_durable_pending(self):
        self.outcomes["001"] = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.execute()
        reopened = fusion.Ledger(self.path)
        self.assertEqual([r["cid"] for r in reopened.rows(self.who)], ["001"])
        self.assertFalse(reopened.rows(fusion.owner("OTHER")))
        with self.assertRaises(ValueError):
            reopened.reserve(self.who, dict(self.courses["002"], batch_code="OTHER-BATCH"))

    async def test_queue_ack_without_official_row_remains_pending(self):
        self.reader.return_value = [result("001", "WRONG"), result("002")]
        await self.execute()
        self.assertEqual(self.attempts, ["001"])
        self.assertEqual(self.summary()["pending_ids"], ["001"])
        self.assertFalse(self.summary()["class_ids"])
        self.assertNotIn(fusion.SELECTED, [e.get("phase") for e in self.events])

    async def test_read_failure_cannot_release_or_display_private_error(self):
        self.reader.side_effect = fusion.ResultError("SYNTHETIC-SECRET")
        await self.execute()
        self.clock.t += 90
        report = await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.assertTrue(report["error"])
        self.assertNotIn("SYNTHETIC-SECRET", repr(report))
        with self.assertRaises(ValueError):
            self.ledger.release(self.who, "001")
        self.assertEqual(self.attempts, ["001"])

    async def test_release_requires_fresh_complete_negative_and_explicit_action(self):
        await self.execute()
        self.clock.t += 59
        report = await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.assertFalse(report["items"][0]["can_release"])
        self.clock.t += 2
        with self.assertRaises(ValueError):
            self.ledger.release(self.who, "001")
        report = await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.assertTrue(report["items"][0]["can_release"])
        self.clock.t += 120
        with self.assertRaises(ValueError):
            self.ledger.release(self.who, "001")
        await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.ledger.release(self.who, "001")
        self.assertFalse(self.ledger.rows(self.who))
        self.assertEqual(self.attempts, ["001"])

    async def test_lab_requires_exact_match(self):
        self.reader.return_value = [result("005", lab="L2")]
        await self.execute([["005"]])
        self.assertEqual(self.summary()["pending_ids"], ["005"])
        self.clock.t += 90
        report = await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.assertFalse(report["items"][0]["can_release"])
        self.reader.return_value = [result("005", lab="L1")]
        report = await fusion.reconcile(self.auth, self.ledger, self.reader)
        self.assertEqual(report["verified"], ["005"])
        self.assertEqual(self.attempts, ["005"])

    async def test_wish_never_counts_as_admission(self):
        self.reader.return_value = [result("004", "V")]
        with self.assertRaises(ValueError):
            await self.execute([["004"]], "live_general", wishes={"004": 4})
        await self.execute([["004"]], "live_general", wishes={"004": 2})
        self.assertEqual(self.sent[0][:2], ("004", 2))
        self.assertEqual(self.summary()["wish_ids"], ["004"])
        self.assertFalse(self.summary()["class_ids"])
        self.reader.assert_called_once_with(self.auth, "V", "01")

    async def test_one_read_per_batch_when_multiple_groups_accepted(self):
        self.reader.return_value = [result("003"), result("001")]
        await self.execute([["001", "002"], ["003"]])
        self.assertEqual(self.attempts, ["001", "003"])
        self.reader.assert_called_once_with(self.auth, "R", "02")
        self.assertCountEqual(self.summary()["class_ids"], ["001", "003"])

    async def test_scheduled_time_is_beijing_and_wait_not_in_elapsed(self):
        start = fusion.instant("2031-03-03T02:00:00Z")
        self.clock.t = start - 40
        refresh = AsyncMock(return_value=deepcopy(self.student))
        await self.execute(mode="live_arm", refresh=refresh)
        refresh.assert_awaited_once()
        self.assertEqual(self.sent, [("001", 1, start)])
        self.assertEqual(self.events[-1]["ms"], 125)

    async def test_scheduled_run_does_not_submit_groups_from_later_batches(self):
        self.student["electiveBatchList"][1]["beginTime"] = "2031-03-03 10:05:00"
        self.catalog["batches"][1]["begin_time"] = "2031-03-03 10:05:00"
        self.clock.t -= 30
        self.reader.return_value = [result("001")]
        await self.execute([["001"], ["004"]], "live_arm")
        self.assertEqual(self.attempts, ["001"])
        self.assertTrue(any(e.get("cid") == "004" and e.get("phase") == "未提交"
                            for e in self.events))

    async def test_outside_window_never_submits(self):
        for t in (fusion.instant(OPEN) - 1, fusion.instant(CLOSE)):
            with self.subTest(now=t):
                self.clock.t = t
                await self.execute()
        self.assertFalse(self.sent)
        self.assertFalse(self.ledger.rows(self.who))

    async def test_backup_cannot_be_sent_after_window_closes(self):
        self.clock.t = fusion.instant(CLOSE) - 0.0625
        self.outcomes["001"] = "full"
        await self.execute()
        self.assertEqual(self.attempts, ["001"])

    async def test_session_mismatch_clock_skew_and_batch_time_change(self):
        for changed in ({"code": "OTHER"}, {"campus": "OTHER"}, {"isMajor": "0"}):
            with self.subTest(fields=changed), self.assertRaises(ValueError):
                fusion.validate_session(self.auth, dict(self.student, **changed), self.catalog, [["001"]])
        self.auth.offset = 2
        with self.assertRaises(ValueError):
            await self.execute()
        self.auth.offset = 0
        self.clock.t -= 40
        stale = deepcopy(self.student)
        stale["electiveBatchList"][0]["beginTime"] = CLOSE
        with self.assertRaises(ValueError):
            await self.execute(mode="live_arm", refresh=AsyncMock(return_value=stale))
        self.assertFalse(self.sent)


class InMemoryHttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.auth = SimpleNamespace(student_code="FICTITIOUS", build_headers=Mock(return_value={}))
        self.courses = fixture()[1]["courses"]
        self.enterContext(patch("fusion.aiohttp.ClientSession", side_effect=AssertionError))
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.enterContext(patch.object(fusion, "asyncio", SimpleNamespace(
            timeout=asyncio.timeout, sleep=Clock().sleep)))

    @staticmethod
    def response(code, msg="", status=200):
        body = json.dumps({"code": code, "msg": msg})
        return nullcontext(SimpleNamespace(status=status, text=AsyncMock(return_value=body)))

    async def send(self, cid, *responses, wish=1):
        self.session = SimpleNamespace(post=Mock(side_effect=responses))
        return await fusion.send_one(self.session, self.auth, self.courses[cid], wish)

    def payload(self):
        first = self.session.post.call_args_list[0]
        self.assertTrue(first.args[0].endswith("/volunteer.do"))
        for call in self.session.post.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertGreater(call.kwargs["timeout"].total, 0)
        return json.loads(first.kwargs["data"]["addParam"])["data"]

    async def test_lab_is_bound_and_polling_never_repeats_submission(self):
        response = self.response
        verdict = await self.send("005", response("1"), response(0), response(1))
        self.assertEqual(verdict, "accepted")
        form = self.payload()
        self.assertEqual(form["teachingClassId"], "005")
        self.assertEqual(form["testTeachingClassID"], "L1")
        self.assertNotIn("chooseVolunteer", form)
        self.assertEqual([c.args[0].split("/")[-1] for c in self.session.post.call_args_list],
                         ["volunteer.do", "studentstatus.do", "studentstatus.do"])

    async def test_wish_form_respects_rank_and_does_not_invent_lab(self):
        status = await self.send("004", self.response("1"), self.response("1"), wish=2)
        self.assertEqual(status, "accepted")
        form = self.payload()
        self.assertEqual(form["chooseVolunteer"], "2")
        self.assertEqual(form["electiveBatchCode"], "V")
        self.assertNotIn("testTeachingClassId", form)
        self.assertNotIn("testTeachingClassID", form)

    async def test_rejection_or_full_at_either_stage(self):
        for msg, expected in [("上课冲突，选课不成功", "conflict"), ("本班已满", "full"),
                              ("已选该课", "uncertain"), ("未知错误", "uncertain")]:
            for queued in (False, True):
                with self.subTest(msg=msg, queued=queued):
                    responses = [self.response("1")] if queued else []
                    responses.append(self.response("-1", msg))
                    self.assertEqual(await self.send("001", *responses), expected)
                    self.assertEqual(self.session.post.call_count, len(responses))

    async def test_transport_error_does_not_replay(self):
        for failure in (TimeoutError(), self.response("1", status=302),
                        self.response("1", status=503),
                        nullcontext(SimpleNamespace(status=200, text=AsyncMock(return_value="<html>")))):
            for queued in (False, True):
                with self.subTest(queued=queued):
                    responses = [self.response("1")] if queued else []
                    responses.append(failure)
                    self.assertEqual(await self.send("001", *responses), "uncertain")
                    self.assertEqual(self.session.post.call_count, len(responses))


if __name__ == "__main__":
    unittest.main()
