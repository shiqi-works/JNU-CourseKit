"""Credential-free Edge bridge transport tests, entirely offline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import fusion
import scanner
import verification
from tests.test_fusion import Clock, fixture, result


class BrowserTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.blocked = [self.enterContext(patch(name, side_effect=AssertionError))
                        for name in ("requests.Session", "requests.get", "aiohttp.ClientSession",
                                     "requests.sessions.Session.request")]
        self.student, self.catalog = fixture()
        self.batch = self.student["electiveBatchList"][0]
        self.batch.update(displayFANKC="1", term="2031-S")
        self.bridge = Mock()
        self.auth = SimpleNamespace(student_code=self.student["code"], campus="1",
                                    browser_request=self.bridge, offset=None)
        root = Path(self.enterContext(TemporaryDirectory()))
        self.catfile = root / "courses_catalog.json"
        self.enterContext(patch.object(scanner, "CATALOG_FILE", str(self.catfile)))
        self.enterContext(patch.object(scanner, "TEXT_OUT_FILE", str(root / "courses.txt")))
        self.ledger = fusion.Ledger(root / "offline.db")
        self.row = dict(teachingClassID="001", courseName="示例", courseNumber="01", teacherName="甲",
                        credit="2.5", teachingPlace="1-16周 星期一 第3节-第4节", canSelect="1", campus="1",
                        isConflict="0", hasTest="0", classCapacity=60, numberOfSelected=22)

    def tearDown(self):
        for forbidden in self.blocked:
            forbidden.assert_not_called()

    def test_scan_and_opening_recheck_use_only_bound_bridge(self):
        self.bridge.return_value = dict(code="1", dataList=[self.row], totalCount=1)
        courses, _ = scanner.scan_all(session_auth=self.auth, session_student=self.student)
        self.assertEqual(set(courses), {"001"})
        self.assertEqual(scanner.refresh_targets(self.auth, self.student, courses, threading.Event()), courses)
        self.assertEqual(self.bridge.call_count, 2)
        for call in self.bridge.call_args_list:
            op, payload, timeout = call.args
            self.assertEqual(op, "programCourse.do")
            self.assertGreater(timeout, 0)
            self.assertEqual(set(payload), {"querySetting"})
            self.assertEqual(json.loads(payload["querySetting"])["data"]["electiveBatchCode"], "R")
        saved = self.catfile.read_bytes()
        self.bridge.side_effect = RuntimeError("private details")
        with self.assertRaisesRegex(ValueError, "已保留原目录"):
            scanner.scan_all(session_auth=self.auth, session_student=self.student)
        self.assertEqual(saved, self.catfile.read_bytes())
        self.assertEqual(self.bridge.call_count, 3)

    def test_no_arbitrary_operation_or_url(self):
        for op in ("https://example.invalid/a", "volunteer.do", "publicCourse.do"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                scanner.fetch_category(None, self.auth, self.batch, op, "FANKC")
        self.bridge.assert_not_called()

    def test_read_only_category_operations_are_narrow(self):
        self.bridge.return_value = dict(code="1", dataList=[], totalCount=0)
        for kind, op in (("TJKC", "recommendedCourse.do"), ("TYKC", "publicCourse.do"),
                         ("XGXK", "publicCourse.do"), ("QXKC", "publicCourse.do")):
            self.assertEqual(scanner.fetch_category(None, self.auth, self.batch, op, kind), [])
            self.assertEqual(self.bridge.call_args.args[0], op)

    def test_result_types_pagination_and_transport_errors(self):
        for kind, op in [("02", "courseResult.do"), ("01", "volunteerResult.do")]:
            self.bridge.side_effect = [dict(code=1, dataList=[result("001")], totalCount=2),
                                       dict(code=1, dataList=[result("002")], totalCount=2)]
            ops, pages = [op, op], ["0", "1"]
            if kind == "01":
                self.bridge.side_effect = [*self.bridge.side_effect, dict(code=1, dataList=[])]
                ops.append("publicCourseResult.do")
                pages.append("0")
            self.assertEqual(verification.read_results(self.auth, "R", kind), [result("001"), result("002")])
            self.assertEqual([call.args[0] for call in self.bridge.call_args_list], ops)
            self.assertEqual([call.args[1]["pageNumber"] for call in self.bridge.call_args_list], pages)
            self.bridge.reset_mock()
        for failed in (TimeoutError("private details"), ConnectionError(), RuntimeError(), [],
                       dict(code="1", loginURL="login", dataList=[])):
            self.bridge.side_effect = [failed]
            with self.assertRaises(verification.ResultError) as raised:
                verification.read_results(self.auth, "R")
            self.assertNotIn("private details", str(raised.exception))
            self.bridge.assert_called_once()
            self.bridge.reset_mock()

    async def test_wish_and_status_are_sent_off_the_event_loop(self):
        caller = threading.get_ident()
        seen = []
        def reply(op, payload, timeout):
            seen.append((op, payload, timeout, threading.get_ident()))
            return {"code": "1"}
        self.bridge.side_effect = reply
        self.assertEqual(await fusion.send_one(None, self.auth, self.catalog["courses"]["004"], 2), "accepted")
        self.assertEqual([item[0] for item in seen], ["volunteer.do", "studentstatus.do"])
        self.assertTrue(all(item[3] != caller and item[2] > 0 for item in seen))
        self.assertEqual(json.loads(seen[0][1]["addParam"])["data"]["chooseVolunteer"], "2")
        self.assertEqual(seen[1][1], {"studentCode": self.auth.student_code})

    async def test_disconnection_never_resends_or_falls_back(self):
        ws = SimpleNamespace(send_json=AsyncMock(), closed=False)
        plan = dict(groups=[["001", "002"], ["003"]], confirm_live=True, options={"mode": "live_now"})
        self.bridge.side_effect = [RuntimeError("disconnect"), TimeoutError()]
        await fusion.execute(ws, self.auth, self.student, self.catalog, plan, self.ledger, now=Clock().time)
        self.assertEqual([c.args[0] for c in self.bridge.call_args_list], ["volunteer.do", "courseResult.do"])
        self.assertEqual(len(self.ledger.rows(fusion.owner(self.auth.student_code))), 1)

    async def test_missing_callback_remains_disconnected(self):
        self.auth.source = "edge"
        self.auth.browser_request = None
        with self.assertRaises(ValueError):
            scanner.scan_all(session_auth=self.auth, session_student=self.student)
        with self.assertRaises(verification.ResultError):
            verification.read_results(self.auth, "R")
        self.assertEqual(await fusion.send_one(None, self.auth, self.catalog["courses"]["001"], 1), "uncertain")
        self.bridge.assert_not_called()

    async def test_status_timeout_does_not_replay_application(self):
        self.bridge.side_effect = [dict(code="1"), TimeoutError()]
        self.assertEqual(await fusion.send_one(None, self.auth, self.catalog["courses"]["001"], 1), "uncertain")
        self.assertEqual([c.args[0] for c in self.bridge.call_args_list], ["volunteer.do", "studentstatus.do"])

    async def test_unconfirmed_plan_never_contacts_bridge(self):
        with self.assertRaises(ValueError):
            await fusion.execute(None, self.auth, self.student, self.catalog, {}, self.ledger)
        self.bridge.assert_not_called()
