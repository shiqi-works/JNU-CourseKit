"""Synthetic read-only responses. Never launch Edge, visit JNU or submit a course."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from managed_edge import ManagedEdge
from verification import ResultError
import stage_results


class StageResults(unittest.TestCase):
    def test_release_reads_final_roster_only_once_after_loading_the_two_notices(self):
        self.formal=[self.row]
        self.assertTrue(hasattr(stage_results,"read_notices"))
        notices=stage_results.read_notices(self.auth,"R")
        result=stage_results.inspect_results(self.auth,"R",self.target,notices=notices)
        self.assertEqual(result["state"],"selected")
        self.assertEqual([op for op,_ in self.calls],["unsuccessful.do","unsuccessful.do","courseResult.do"])

    def setUp(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.target = dict(class_id="0004", course_number="003", course_name="测试课程",
                           teacher="测试教师", batch_code="V", campus="1")
        self.calls = []
        self.auth = SimpleNamespace(student_code="S", campus="1", source="edge", browser_request=self.read)
        self.row = dict(teachingClassID="0004", courseNumber="003", electiveBatchCode="R",
                        studentCode="S", campus="1", teachingClassType="XGXK")
        self.lost = dict(self.row, courseName="测试课程", teacherName="测试教师",
                         deleteOperateTypeName="电脑筛选落选", deleteOperateTime="2027-01-03 11:00:00")
        self.formal, self.unread, self.history = [], [self.lost], []

    def read(self, op, args, timeout):
        self.calls.append((op, args))
        self.assertEqual((args["studentCode"], args["electiveBatchCode"]), ("S", "R"))
        if op == "courseResult.do":
            rows = self.formal
        else:
            self.assertEqual(op, "unsuccessful.do")
            self.assertEqual(set(args), {"studentCode", "electiveBatchCode", "isRead"})
            rows = {"0": self.unread, "1": self.history}[args["isRead"]]
        if isinstance(rows, Exception):
            raise rows
        if isinstance(rows, dict):
            return rows
        return dict(code="1", dataList=rows, totalCount=len(rows))

    def observe(self):
        return stage_results.inspect_results(self.auth, "R", self.target)

    def test_missed_requires_explicit_evidence_even_for_read_notice(self):
        for flag in ("0", "1"):
            self.calls.clear()
            self.unread, self.history = ([self.lost], []) if flag == "0" else ([], [self.lost])
            self.assertEqual(self.observe()["state"], "missed")
            self.assertEqual([args.get("isRead") for _, args in self.calls], [None, "0", "1"])
        self.history = []
        self.assertEqual(self.observe()["state"], "unknown")

    def test_site_notice_shape_without_course_number_and_china_time(self):
        self.unread = [dict(teachingClassID="0004", courseName="测试课程", teacherName="测试教师",
                            deleteOperateTypeName="电脑自动筛选落选", deleteOperateTime="2027-01-02T02:00:00Z")]
        self.assertEqual(self.observe()["state"], "missed")
        self.unread[0]["deleteOperateTime"] = "2027-01-02T01:59:59Z"
        self.assertEqual(self.observe()["state"], "unknown")

    def test_formal_query_never_falls_back_to_an_unbound_session(self):
        del self.auth.browser_request
        with self.assertRaises(ResultError):
            stage_results.read_formal(self.auth, "R", self.target)
        self.assertEqual(self.observe()["state"], "unknown")
        self.assertFalse(self.calls)

    def test_formal_enrollment_wins_over_old_notices_and_another_section_blocks(self):
        for cid in ("0004", "OTHER"):
            self.calls.clear()
            self.formal = [dict(self.row, teachingClassID=cid)]
            result = self.observe()
            self.assertEqual(result["state"], "selected")
            self.assertEqual(result["rows"], self.formal)
            self.assertEqual([op for op,_ in self.calls], ["courseResult.do"])

    def test_earlier_professional_course_remains_in_fixed_rows(self):
        self.formal = [dict(self.row, teachingClassID="002", courseNumber="002",
                            teachingClassType="FANKC", electiveBatchCode="EARLIER")]
        result = self.observe()
        self.assertEqual(result["state"], "missed")
        self.assertEqual(result["rows"], self.formal)

    def test_wish_and_incomplete_or_inconsistent_rows_never_prove_formal_status(self):
        for bad in (dict(electiveBatchCode="V", chooseVolunteer="1"), dict(electiveBatchCode="V"),
                    dict(courseNumber="other"), dict(studentCode="other"), dict(campus="2"),
                    dict(teachingClassID="other", courseNumber=None), dict(teacherName="不同教师")):
            with self.subTest(bad=bad):
                self.formal = [dict(self.row, **bad)]
                self.assertEqual(self.observe()["state"], "unknown")
                with self.assertRaises(ResultError):
                    stage_results.read_formal(self.auth, "R", self.target)

    def test_stale_unrelated_manual_or_ambiguous_notice_never_authorizes(self):
        for bad in (dict(teachingClassID="4"), dict(courseName="其他"), dict(teacherName="其他"),
                    dict(courseNumber="3"), dict(electiveBatchCode="EARLIER"), dict(studentCode="S2"),
                    dict(campus="2"), dict(deleteOperateTime="2026-01-03"), dict(deleteOperateTime=""),
                    dict(deleteOperateTime="2027-01-05"), dict(deleteOperateTypeName="自行退选"),
                    dict(deleteOperateTypeName="未落选"), dict(deleteOperateTypeName=""), dict(isRead="1")):
            with self.subTest(bad=bad):
                self.unread = [dict(self.lost, **bad)]
                self.assertEqual(self.observe()["state"], "unknown")
        self.unread = [self.lost]
        self.history = [dict(self.lost, deleteOperateTypeName="手动退选")]
        self.assertEqual(self.observe()["state"], "unknown")

    def test_failure_of_either_history_or_formal_check_stops(self):
        for bad in (TimeoutError("SECRET"), {"code": "0"}, {"code": "1", "dataList": [], "hasNext": True},
                    {"code": "1", "dataList": [], "totalCount": 1}, {"code": "1", "loginURL": "SECRET"},
                    {"code": "1", "dataList": [], "pageNumber": 2}):
            for channel in ("history", "formal"):
                with self.subTest(channel=channel, bad=bad):
                    setattr(self, channel, bad)
                    result = self.observe()
                    self.assertEqual(result["state"], "unknown")
                    self.assertNotIn("SECRET", result["detail"])
                    setattr(self, channel, [])

    def test_mismatched_target_and_wrong_term_stop_before_action(self):
        self.target["term"] = "2026-2027-2"
        self.unread = [dict(self.lost, term="2025-2026-2")]
        self.assertEqual(self.observe()["state"], "unknown")
        self.unread = [self.lost]
        self.target["student_code"] = "OTHER"
        self.calls.clear()
        self.assertEqual(self.observe()["state"], "unknown")
        self.assertEqual(self.calls, [])

    def test_duplicate_or_missing_notice_never_proves_lost(self):
        self.history = [self.lost]
        self.assertEqual(self.observe()["state"], "unknown")
        self.history = []
        self.unread = [dict(self.lost, teachingClassID="", courseNumber="003")]
        self.assertEqual(self.observe()["state"], "unknown")


class ManagedReadOnly(unittest.IsolatedAsyncioTestCase):
    async def test_only_current_selectable_regular_batch(self):
        mgr = SimpleNamespace(auth=SimpleNamespace(student_code="S", campus="1"),
                              student_data={"electiveBatchList": [dict(code="R", typeCode="02", canSelect="1")]})
        edge = ManagedEdge(mgr)
        edge.ws, edge.connected_tab = object(), True
        edge.page = SimpleNamespace(is_closed=lambda:False, url="https://jwxk.jnu.edu.cn/",
                                    evaluate=AsyncMock(return_value={"data":{"code":"1"}}))
        for batch in ("R", "OLD"):
            payload = dict(studentCode="S", electiveBatchCode=batch, isRead="0")
            call = edge.request(edge.ws, "S", "unsuccessful.do", payload, 1)
            if batch=="R":
                self.assertEqual(await call, {"data":{"code":"1"}})
            else:
                with self.assertRaises(ValueError):
                    await call
        edge.page.evaluate.assert_awaited_once()
