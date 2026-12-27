"""只用虚构目录和内存响应测试排课、备选与扫描，不访问真实服务。"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import scanner
from plan_guard import lab_id, validate_plan


def row(cid, number, day="一", batch="A", **kwargs):
    base = dict(class_id=cid, course_number=number, course_name="示例" + number,
                campus="1", credit="2.5", batch_code=batch, batch_type="02",
                teaching_class_type="FANKC", has_test=False, is_conflict=False,
                is_major="1", can_select="1", time_place=f"1-16周 星期{day} 第3节-第4节")
    return dict(base, **kwargs)


def fixture():
    rows = [row("01", "001"), row("02", "001", "二", batch="B"),
            row("03", "002", "三"), row("04", "002", "四"), row("05", "003", "五")]
    return dict(complete=True, student=dict(code="fake", campus="1"),
                batches=[dict(code=b, type_code="02") for b in "AB"],
                courses={c["class_id"]: c for c in rows})


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.catalog = fixture()
        self.c = self.catalog["courses"]
        self.groups = [["01", "02"], ["03", "04"]]

    def validate(self, **opts):
        validate_plan(self.catalog, self.groups, ["05"], **dict({"live": True}, **opts))

    def test_group_invariants(self):
        self.validate(credit_limit=7.5)
        for groups in [[["01", "03"]], [["01"], ["02"]], [["01"], ["05"]],
                       [[1]], [["01", "01"]], [["unknown"]], [[]], []]:
            with self.subTest(groups=groups), self.assertRaises(ValueError):
                validate_plan(self.catalog, groups, ["05"], live=True)

    def test_fixed_needs_time_but_no_application_flags(self):
        self.c["05"].update(can_select="", is_conflict=None,
                            review_reasons=["缺少可选标记","缺少冲突标记","主辅修标记不明确"])
        self.validate()
        self.c["05"]["time_place"]=self.c["01"]["time_place"]
        with self.assertRaisesRegex(ValueError, "上课冲突"):
            self.validate()

    def test_mocks_for_rehearsal_only(self):
        minimal = {"courses": {"1": {"selected": 1}, "2": {"capacity": 2}}}
        validate_plan(minimal, [["1", "2"]], [])
        with self.assertRaises(ValueError):
            validate_plan(minimal, [["1", "2"]], [], live=True)

    def test_credit_counts_max_of_group_and_fixed(self):
        self.c["04"]["credit"] = "3"
        self.validate(credit_limit=8)
        for cap in [7.5, "?", -2, True, float("nan")]:
            with self.subTest(cap=cap), self.assertRaises(ValueError):
                self.validate(credit_limit=cap)

    def test_week_parity_and_all_backup_combinations(self):
        self.c["02"]["time_place"] = "1-8周(单) 星期日 第3节，9-16周 周五 第5-6节"
        self.c["04"]["time_place"] = "1-16周（双） 周天 第3节"
        self.validate()
        self.c["04"]["time_place"] += "；7、10周 星期日 第3-4节"
        for live in (True, False):
            with self.assertRaisesRegex(ValueError, "撞课|上课冲突"):
                self.validate(live=live)
        self.c["04"]["time_place"] = "1周 星期五 第3节"
        with self.assertRaisesRegex(ValueError, "撞课|上课冲突"):
            self.validate()

    def test_period_13_is_valid_and_conflicts(self):
        self.c["01"]["time_place"] = "1-16周 星期一 第13节"
        self.c["03"]["time_place"] = "1-16周 星期一 第12-13节"
        with self.assertRaisesRegex(ValueError, "撞课|上课冲突"):
            self.validate()
        self.c["03"]["time_place"] = "1-16周 星期一 第12节"
        self.validate()

    def test_exam_overlap_is_half_open(self):
        self.c["02"]["exam_time"] = "2027-05-04 10:00-11:00(星期二)"
        self.c["04"]["exam_time"] = "2027-05-04 11:00-12:00"
        self.validate()
        self.c["04"]["exam_time"] = "2027-05-04 10:59-12:00"
        with self.assertRaisesRegex(ValueError, "撞考|考试冲突"):
            self.validate()

    def test_rejects_malformed_or_ambiguous_rows(self):
        for field, value in [("course_number", 1), ("class_id", "9"), ("campus", "3"),
                             ("time_place", "1-3周 星期一 第1节，周三未确定"),
                             ("exam_time", "2027-05-04 11:00-12:00, 2027-05-07 待定"),
                             ("exam_time", "2027-02-30 10:00-12:00"), ("credit", "NaN"),
                             ("can_select", "0"), ("is_conflict", True), ("has_test", True),
                             ("batch_code", "C"), ("batch_type", "01"), ("teaching_class_type", ""),
                             ("variants", [{}, {}]), ("review_reasons", ["待确认"])]:
            with self.subTest(field=field), patch.dict(self.c["02"], {field: value}):
                with self.assertRaises(ValueError):
                    self.validate()
        self.catalog["complete"] = False
        with self.assertRaises(ValueError):
            self.validate()

    def test_experiment_needs_explicit_binding(self):
        c = self.c["01"]
        c.update(has_test=True, test_class_ids=["0003", "0004"])
        self.assertEqual(lab_id(c), "")
        c["test_class_id"] = "0004"
        self.assertEqual(lab_id(c), "0004")
        self.validate()
        c["test_class_id"] = "999"
        self.assertEqual(lab_id(c), "")
        with self.assertRaisesRegex(ValueError, "实验"):
            self.validate()
        c.update(test_class_id="0003", has_test=False)
        self.assertEqual(lab_id(c), "")
        with self.assertRaisesRegex(ValueError, "实验"):
            self.validate()

    def test_same_group_can_overlap_but_fixed_and_cross_term_cannot(self):
        self.c["02"]["time_place"] = self.c["01"]["time_place"]
        self.c["05"]["can_select"] = "0"
        self.validate()
        self.c["01"]["term"] = "2027春"
        self.c["02"]["term"] = "2027秋"
        with self.assertRaisesRegex(ValueError, "学期"):
            self.validate()


class ScannerTests(unittest.TestCase):
    def setUp(self):
        self.auth = SimpleNamespace(student_code="tester-001", campus="1",
                                    build_headers=lambda kind: {})
        self.batch = dict(code="A", name="示例批次", typeCode="02", term="2027春",
                          isMajor="1", displayFANKC="1", canSelect="1")
        self.student = dict(code=self.auth.student_code, campus="1", electiveBatchList=[self.batch])
        self.item = dict(teachingClassID="001", courseName="示例", courseNumber="0001",
                         campus="1", canSelect="1", hasTest="0", isConflict="0", credit="2",
                         teachingTimeList=[dict(dayOfWeek=2, weekName="1-8周", beginSection=3, endSection=4)])

    def test_flat_and_nested_course_fields(self):
        for raw in [self.item, dict(courseNumber="0001", tcList=[self.item])]:
            c, = scanner._flatten_course_item(raw, self.batch, "FANKC")
            self.assertEqual((c["class_id"], c["course_number"]), ("001", "0001"))
            self.assertFalse(c["review_reasons"])
            cat = fixture()
            cat["courses"]["001"] = c
            validate_plan(cat, [["001"]], [], live=True)
        missing = dict(self.item, canSelect=None)
        c, = scanner._flatten_course_item(missing, self.batch, "FANKC")
        self.assertNotEqual(c["can_select"], "1")
        self.assertTrue(c["review_reasons"])
        labs = dict(self.item, hasTest="1", testClasses=[{"testTeachingClassID": "09"}])
        c, = scanner._flatten_course_item(labs, self.batch, "FANKC")
        self.assertEqual(lab_id(c), "")
        self.assertTrue(c["review_reasons"])

    @staticmethod
    def reply(records, total):
        response = Mock(status_code=200)
        response.json.return_value = dict(code="1", dataList=records, totalCount=total)
        return response

    def test_incomplete_or_duplicate_pages(self):
        for pages in [[self.reply([], 1)], [self.reply([self.item], None)],
                      [self.reply([self.item], 2), self.reply([self.item], 2)],
                      [self.reply([self.item], 2), self.reply([], 2)],
                      [self.reply([self.item], 3), self.reply([self.item], 2)]]:
            session = Mock()
            session.post.side_effect = pages
            with self.assertRaises(ValueError):
                scanner.fetch_category(session, self.auth, self.batch, "programCourse.do",
                                       "FANKC", page_size=1, max_pages=2)

    def test_pagination_uses_raw_count_and_fails_closed_for_invalid_fields(self):
        session = Mock()
        batch = dict(self.batch, isMajor="0")
        second = dict(self.item, teachingClassID="002", isMajor="1")
        third = dict(self.item, teachingClassID="003", testTeachingClassID="0003", hasTest="1")
        session.post.side_effect = [self.reply([dict(tcList=[self.item, second])], 2),
                                    self.reply([third], 2)]
        found = scanner.fetch_category(session, self.auth, batch, "programCourse.do",
                                      "FANKC", page_size=1, max_pages=2)
        self.assertEqual([row["class_id"] for row in found], ["001", "002", "003"])
        self.assertTrue(found[1]["review_reasons"])
        self.assertEqual(lab_id(found[-1]), "0003")
        for page, call in enumerate(session.post.call_args_list):
            payload = json.loads(call.kwargs["data"]["querySetting"])
            self.assertEqual(payload["data"]["isMajor"], "0")
            self.assertEqual(payload["pageNumber"], str(page))
            self.assertFalse(call.kwargs["allow_redirects"])
        with self.assertRaises(ValueError):
            scanner._flatten_course_item({"courseName": "示例"}, batch, "FANKC")

    def test_same_class_multiple_batches_is_not_silently_overwritten(self):
        a, = scanner._flatten_course_item(self.item, self.batch, "FANKC")
        b, = scanner._flatten_course_item(self.item, dict(self.batch, code="B"), "FANKC")
        merged = scanner._index([a, b])["001"]
        self.assertEqual([c["batch_code"] for c in merged["variants"]], ["A", "B"])
        self.assertFalse(merged["can_select"])
        self.assertTrue(merged["review_reasons"])

    def test_same_section_under_multiple_entries_must_agree(self):
        a, = scanner._flatten_course_item(dict(self.item,campus=None),dict(self.batch,campus="1"),"FANKC")
        self.assertEqual(a["campus"],"1")
        b=dict(a,teaching_class_type="QXKC")
        self.assertEqual(scanner._index([b,a])["001"]["teaching_class_type"],"FANKC")
        self.assertEqual(scanner._index([b,a])["001"]["also_listed"],["QXKC"])
        self.assertIn("variants",scanner._index([a,dict(b,credit="3")])["001"])
        self.assertIn("variants",scanner._index([a,dict(b,can_select="0")])["001"])

    def test_scanner_session_and_catalog_integrity(self):
        with tempfile.TemporaryDirectory() as d, patch.object(scanner.requests, "Session") as session, \
                patch.object(scanner, "CATALOG_FILE", str(Path(d) / "test.json")), \
                patch.object(scanner, "TEXT_OUT_FILE", str(Path(d) / "test.txt")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            def scan(**opts):
                scanner.scan_all(session_auth=self.auth, session_student=self.student, **opts)

            with self.assertRaises(ValueError):
                scanner.scan_all()
            with patch.dict(self.student, code="different"), self.assertRaises(ValueError):
                scan()
            session.assert_not_called()
            post = session.return_value.__enter__.return_value.post
            post.return_value = self.reply([self.item], 1)
            self.batch["displayTJKC"] = "1"
            scan()
            path = Path(scanner.CATALOG_FILE)
            saved = json.loads(path.read_text("utf-8"))
            self.assertEqual(saved["courses"]["001"]["also_listed"], ["TJKC"])
            self.assertFalse(saved["courses"]["001"]["review_reasons"])
            before = path.read_bytes()
            post.return_value = self.reply([], 2)
            with self.assertRaises(ValueError):
                scan()
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn(self.auth.student_code, out.getvalue())
            post.return_value = self.reply([dict(self.item, teachingClassID="4")], 1)
            scan(keyword="示例")
            self.assertEqual(set(json.loads(path.read_text("utf-8"))["courses"]), {"001", "4"})
            self.auth.student_code = self.student["code"] = "tester-002"
            post.return_value = self.reply([dict(self.item, teachingClassID="2")], 1)
            scan(keyword="示例")
            self.assertNotIn("001", json.loads(path.read_text("utf-8"))["courses"])
            self.batch["term"] = "2027秋"
            post.return_value = self.reply([dict(self.item, teachingClassID="3")], 1)
            scan(keyword="示例")
            self.assertNotIn("2", json.loads(path.read_text("utf-8"))["courses"])


if __name__ == "__main__":
    unittest.main()
