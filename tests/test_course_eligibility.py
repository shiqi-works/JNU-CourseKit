"""Only synthetic course lists and stubbed read operations."""
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import scanner


class CourseEligibility(TestCase):
    def setUp(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.enterContext(patch("scanner.time.sleep"))
        root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(scanner,"CATALOG_FILE",str(root/"catalog.json")))
        self.enterContext(patch.object(scanner,"TEXT_OUT_FILE",str(root/"classes.txt")))
        self.request=Mock()
        self.auth=SimpleNamespace(student_code="S",campus="1",browser_request=self.request)
        self.batch=dict(code="B",typeCode="01",canSelect="1",displayXGXK="1",campus="1")
        self.student=dict(code="S",campus="1",electiveBatchList=[self.batch])
        self.raw=dict(teachingClassID="005",courseNumber="X",courseName="虚构通选课",credit="2",
                      isConflict="0",isFull="0",hasTest="0",canSelect=None,
                      teachingPlace="1-8周 星期一 第3节-第4节")
        self.check=dict(code="1",canSelect="1",isMajor="1",teachingClassType="XGXK")

    def scan(self, item=None, check=None):
        self.request.reset_mock()
        self.request.side_effect=[dict(code="1",dataList=[item or self.raw],totalCount=1),
                                  self.check if check is None else check]
        return scanner.scan_all(session_auth=self.auth,session_student=self.student)[0]["005"]

    def test_initial_and_opening_use_same_round_major_and_check(self):
        row=self.scan()
        self.assertEqual((row["can_select"],row["is_major"],row["review_reasons"]),("1","1",[]))
        self.assertEqual(self.request.call_args.args[:2],("canchoose",dict(teachingClassId="005",electiveBatchCode="B")))
        self.assertEqual(json.loads(self.request.call_args_list[0].args[1]["querySetting"])["data"]["isMajor"],"1")
        self.request.side_effect=[dict(code="1",dataList=[self.raw],totalCount=1),self.check]
        refreshed=scanner.refresh_targets(self.auth,self.student,{"005":row},threading.Event())
        self.assertEqual(refreshed["005"],row)
        self.assertEqual(self.request.call_count,4)

    def test_explicit_denial_and_unknown_flags_are_not_overridden(self):
        for field in [dict(canSelect="0"),dict(isChoose="1"),dict(inQuene="1"),dict(isConflict="1"),
                      dict(canSelect="?"),dict(isMajor="0"),dict(isConflict=None)]:
            with self.subTest(field=field):
                self.assertNotEqual(self.scan(dict(self.raw,**field))["can_select"],"1")
                self.request.assert_called_once()
        self.assertEqual(self.scan(check=dict(self.check,canSelect="0"))["can_select"],"0")

    def test_unrelated_or_incomplete_check_does_not_grant(self):
        for bad in [dict(self.check,canSelect=""),dict(self.check,teachingClassType="TJKC"),
                    dict(self.check,isMajor="0"),dict(code="1"),dict(code="0"),ValueError()]:
            row=self.scan(check=bad)
            self.assertEqual(row["can_select"],"")
            self.assertIn("缺少可选标记", row["review_reasons"])
            self.assertEqual(self.request.call_count,2)

    def test_duplicate_menus_use_one_exact_school_match(self):
        self.batch.update(typeCode="02",displayFANKC="1",displayTJKC="1",displayXGXK="0")
        raw=dict(code="1",dataList=[dict(tcList=[self.raw])],totalCount=1)
        self.request.side_effect=[raw,raw,dict(self.check,teachingClassType="TJKC")]
        rows,_=scanner.scan_all(session_auth=self.auth,session_student=self.student)
        self.assertEqual(self.request.call_count,3)
        self.assertEqual(rows["005"]["teaching_class_type"],"TJKC")
        self.assertEqual(rows["005"]["also_listed"],["FANKC"])
        self.assertEqual(rows["005"]["can_select"],"1")

    def test_nested_null_inherits_but_conflicting_flags_are_held(self):
        row=self.scan(dict(canSelect="1",tcList=[self.raw]))
        self.assertEqual(row["can_select"],"1")
        self.request.assert_called_once()
        row=self.scan(dict(canSelect="0",tcList=[dict(self.raw,canSelect="1")]))
        self.assertIn("教学班可选标记异常或不一致",row["review_reasons"])
        self.request.assert_called_once()

    def test_minor_value_and_explicit_disagreement(self):
        self.batch["isMajor"]="0"
        row=self.scan(check=dict(self.check,isMajor="0"))
        self.assertEqual((row["can_select"],row["is_major"]),("1","0"))
        self.assertEqual(json.loads(self.request.call_args_list[0].args[1]["querySetting"])["data"]["isMajor"],"0")
        row=self.scan(dict(self.raw,isMajor="1"))
        self.assertIn("主辅修标记与批次不一致",row["review_reasons"])
