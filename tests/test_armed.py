"""模拟开选瞬间的只读复核。测试中禁止访问学校或使用真实账号。"""
import asyncio
import json
import unittest
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import fusion
import scanner
from plan_guard import validate_plan
from tests.test_fusion import CLOSE, OPEN, Clock, fixture, result


class ArmedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.enterContext(patch("fusion.aiohttp.ClientSession", return_value=nullcontext(object())))
        self.enterContext(patch("fusion.send_one", side_effect=AssertionError))
        self.enterContext(patch("fusion.read_results", side_effect=AssertionError))
        self.clock = Clock()
        self.open = fusion.instant(OPEN)
        self.clock.t = self.open - 35
        self.ledger = fusion.Ledger(Path(self.enterContext(TemporaryDirectory()), "offline.db"))
        self.student, self.cat = fixture()
        self.batch = self.student["electiveBatchList"][0]
        self.batch.update(displayFANKC="1", term="2031-S")
        self.auth = SimpleNamespace(student_code=self.student["code"], campus="1",
                                    build_headers=lambda _: {}, offset=None)
        self.raw = []
        for cid in ("001", "002"):
            before = self.cat["courses"][cid]
            row = dict(teachingClassID=cid, courseName="虚构课", courseNumber="01", teacherName="甲",
                       credit="2.5", teachingPlace=before["time_place"], canSelect="1", campus="1",
                       isConflict="0", hasTest="0", classCapacity=60, numberOfSelected=22)
            self.raw.append(row)
            old = dict(row, canSelect="0" if cid == "001" else None, numberOfSelected=2)
            self.cat["courses"][cid], = scanner._flatten_course_item(old, self.batch, "FANKC")
        self.ws = SimpleNamespace(send_json=AsyncMock(), closed=False)
        self.refresh = AsyncMock(return_value=deepcopy(self.student))
        self.post = self.enterContext(patch("requests.sessions.Session.post", side_effect=self.reply))
        self.sender = AsyncMock(return_value="accepted")
        self.payload = dict(confirm_live=True, groups=[["001", "002"]], options={"mode": "live_arm"})

    def reply(self, url, data, **kwargs):
        self.assertGreaterEqual(self.clock.time(), self.open)
        self.assertTrue(url.endswith("/elective/programCourse.do"))
        self.assertFalse(kwargs["allow_redirects"])
        setting = json.loads(data["querySetting"])
        self.assertEqual(setting["data"]["electiveBatchCode"], "R")
        reply = Mock(status_code=200)
        reply.json.return_value = dict(code="1", dataList=self.raw, totalCount=len(self.raw))
        return reply

    async def run_plan(self, **opts):
        await fusion.execute(self.ws, self.auth, self.student, self.cat, dict(self.payload, **opts),
                             self.ledger, sender=self.sender, refresh=self.refresh,
                             reader=Mock(return_value=[result("001"), result("002")]),
                             now=self.clock.time, sleep=self.clock.sleep)

    async def blocked(self, **opts):
        self.clock.t = self.open - 35
        with self.assertRaises(ValueError):
            await self.run_plan(**opts)
        self.sender.assert_not_awaited()
        self.assertFalse(self.ledger.rows(fusion.owner(self.auth.student_code)))

    async def test_wait_then_one_read_for_both_choices_and_apply_once(self):
        original = deepcopy(self.cat)
        async def check_at_open():
            self.assertEqual(self.clock.time(), self.open)
            self.sender.assert_not_awaited()
            return deepcopy(self.student)
        self.refresh.side_effect = check_at_open
        await self.run_plan()
        self.refresh.assert_awaited_once()
        self.post.assert_called_once()
        self.sender.assert_awaited_once()
        sent = self.sender.await_args.args[2]
        self.assertEqual((sent["class_id"], sent["can_select"], sent["selected"]), ("001", "1", 22))
        self.assertEqual(self.cat, original)

    async def test_immediate_wrong_flags_or_no_confirmation_do_not_arm(self):
        await self.blocked(options={"mode": "live_now"})
        await self.blocked(confirm_live=False)
        await self.blocked(credit_limit=1)
        for change in (dict(is_conflict=True), dict(is_conflict=None), dict(can_select="?"),
                       dict(review_reasons=["缺少可选标记", "缺少冲突标记"]),
                       dict(variants=[{}]), dict(has_test=True), dict(campus="4")):
            with self.subTest(change=change), patch.dict(self.cat["courses"]["002"], change):
                await self.blocked()
        self.clock.t = self.open
        with self.assertRaises(ValueError):
            await self.run_plan()
        self.refresh.assert_not_awaited()
        self.post.assert_not_called()
        self.sender.assert_not_awaited()

    async def test_mixed_opening_times_are_rejected_before_wait(self):
        self.student["electiveBatchList"][1]["beginTime"] = "2031-03-03 10:01:00"
        self.cat["batches"][1]["begin_time"] = "2031-03-03 10:01:00"
        await self.blocked(groups=[["001"], ["004"]])
        self.refresh.assert_not_awaited()
        self.post.assert_not_called()

    async def test_batch_or_account_changes_stop_before_query(self):
        self.refresh.return_value = None
        await self.blocked()
        for change in (dict(canSelect="0"), dict(displayFANKC="0"), dict(typeCode="01"),
                       dict(term="2032-S"), dict(endTime=OPEN), dict(isMajor="0"),
                       dict(campusCode="2")):
            fresh = deepcopy(self.student)
            fresh["electiveBatchList"][0].update(change)
            self.refresh.return_value = fresh
            with self.subTest(change=change):
                await self.blocked()
        self.refresh.return_value = dict(self.student, code="OTHER")
        await self.blocked()
        self.post.assert_not_called()

    async def test_any_changed_backup_blocks_entire_plan(self):
        for change in (dict(canSelect="0"), dict(canSelect=None), dict(isConflict="1"),
                       dict(courseNumber="09"), dict(teachingClassID="003"), dict(campus="2"),
                       dict(teacherName="乙"), dict(credit="3"), dict(term="2031-F"),
                       dict(teachingPlace="1-16周 星期五 第3节"), dict(examTime="2031-06-01 09:00-10:00"),
                       dict(hasTest="1", testTeachingClassID="L1")):
            with self.subTest(change=change), patch.dict(self.raw[1], change):
                await self.blocked()
        self.raw.append(dict(self.raw[1]))
        await self.blocked()

    async def test_read_error_and_expiry_have_no_retry_or_write(self):
        self.post.side_effect = scanner.requests.Timeout()
        await self.blocked()
        self.post.assert_called_once()
        def expire(*args, **kwargs):
            self.clock.t = fusion.instant(CLOSE)
            return self.reply(*args, **kwargs)
        self.post.side_effect = expire
        await self.blocked()
        self.assertEqual(self.post.call_count, 2)

    async def test_cancel_during_read_aborts_before_submit(self):
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        def slow_query(_auth, _student, _targets, cancelled):
            loop.call_soon_threadsafe(started.set)
            cancelled.wait(timeout=3)
        with patch.object(scanner, "refresh_targets", side_effect=slow_query) as read:
            task = asyncio.create_task(self.run_plan())
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(read.call_args.args[-1].is_set())
        self.sender.assert_not_awaited()

    def test_period_thirteen_does_not_overlap_next_day_or_week(self):
        courses = self.cat["courses"]
        courses["001"]["time_place"] = "1周 星期一 第13节，1周 星期日 第13节"
        courses["003"]["time_place"] = "1周 星期二 第1节，2周 星期一 第1节"
        validate_plan(self.cat, [["001"], ["003"]], [])
        courses["003"]["time_place"] = "1周 星期日 第12-13节"
        with self.assertRaisesRegex(ValueError, "上课冲突"):
            validate_plan(self.cat, [["001"], ["003"]], [])
        courses["003"]["time_place"] = "1周 星期日 第14节"
        with self.assertRaisesRegex(ValueError, "无效"):
            validate_plan(self.cat, [["001"], ["003"]], [])
