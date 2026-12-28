"""只使用内存响应，绝不发起网络请求。"""

import unittest
from unittest.mock import Mock, patch

import requests

from verification import ResultError, class_id, lab_id, matches, read_results


def response(body, status=200):
    res = Mock(status_code=status)
    res.json.return_value = body
    return res


def page(*rows, **metadata):
    return response({"code": "1", "dataList": list(rows), **metadata})


class ReadResultsTests(unittest.TestCase):
    def setUp(self):
        self.auth = Mock(student_code="SYNTHETIC")
        self.auth.build_headers.return_value = {"language": "zh_cn"}
        self.get = self.enter_patch("verification.requests.get")

    def enter_patch(self, name):
        p = patch(name)
        self.addCleanup(p.stop)
        return p.start()

    def test_paginated_original_rows_and_http_options(self):
        first = {"teachingClassID": "001", "batchCode": "B", "opaque": 7}
        second = {"teachingClassId": "002", "electiveBatchCode": "B"}
        self.get.side_effect = [
            page(first, pageNumber=0, pageSize=1, totalCount="2"),
            response({"code": 1, "data": {"dataList": [second], "pageNumber": "1", "total": 2}}),
        ]
        results = read_results(self.auth, "B")
        self.assertEqual(results, [first, second])
        self.assertIs(results[0], first)
        self.assertEqual(self.get.call_count, 2)
        for index, call in enumerate(self.get.call_args_list):
            self.assertTrue(call.args[0].endswith("/elective/courseResult.do"))
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertTrue(all(t > 0 for t in call.kwargs["timeout"]))
            self.assertEqual(call.kwargs["params"]["pageNumber"], str(index))
            self.assertEqual(call.kwargs["params"]["electiveBatchCode"], "B")

    def test_volunteer_distinct_from_final(self):
        row = {"teachingClassID": "111", "chooseVolunteer": "1"}
        public = dict(teachingClassID="222", teachingClassType="XGXK", chooseVolunteer="2",
                      electiveBatchCode="B", studentCode="SYNTHETIC", campus="1")
        self.auth.campus = "1"
        self.get.side_effect = [response({"code": "1", "data": [row]}), page(public)]
        self.assertEqual(read_results(self.auth, "B", "01"), [row, public])
        self.assertEqual([call.args[0].split("/")[-1] for call in self.get.call_args_list],
                         ["volunteerResult.do", "publicCourseResult.do"])
        self.assertEqual([call.args for call in self.auth.build_headers.call_args_list], [("01",), ("01",)])

    def test_public_result_failure_cannot_clear_a_wish(self):
        self.auth.campus = "1"
        row = dict(teachingClassID="222", electiveBatchCode="B", chooseVolunteer="1")
        for bad in (page(dict(row, studentCode="OTHER")), page(dict(row, campus="2")),
                    page(dict(row, electiveBatchCode="C")), response({"code": 0}),
                    page(row), requests.Timeout()):
            with self.subTest(), self.assertRaises(ResultError):
                self.get.side_effect = [page(row), bad]
                read_results(self.auth, "B", "01")

    def test_mixed_final_page_must_correspond_to_a_real_public_wish(self):
        self.auth.campus = "1"
        fixed = dict(teachingClassID="111", electiveBatchCode="R")
        public = dict(teachingClassID="222", teachingClassType="XGXK", chooseVolunteer="1",
                      electiveBatchCode="V", studentCode="SYNTHETIC", campus="1", courseNumber="009")
        mixed = page(fixed, public, totalCount=2)
        self.get.side_effect = [mixed, page(public)]
        self.assertEqual(read_results(self.auth, "R"), [fixed])
        self.assertTrue(self.get.call_args.args[0].endswith("/elective/publicCourseResult.do"))
        self.assertEqual(self.get.call_args.kwargs["params"]["electiveBatchCode"], "V")
        for bad in (page(), page(dict(public, teachingClassID="333")), page(dict(public, chooseVolunteer="2")),
                    page(dict(public, courseNumber="008")), page(dict(public, testTeachingClassID="L"))):
            with self.subTest(), self.assertRaises(ResultError):
                self.get.side_effect = [mixed, bad]
                read_results(self.auth, "R")

    def test_confirmed_empty_list(self):
        self.get.return_value = page(totalCount=0)
        self.assertEqual(read_results(self.auth, "B"), [])

    def test_unknown_total_needs_short_last_page(self):
        self.get.side_effect = [
            page({"teachingClassID": "1"}, {"teachingClassId": "2"}, pageSize="2"),
            page({"teachingClassID": "3"}),
        ]
        self.assertEqual(len(read_results(self.auth, "B")), 3)
        self.assertEqual(self.get.call_count, 2)
        self.get.side_effect = [
            page({"teachingClassID": "1"}, hasMore=True, totalPages=2),
            page({"teachingClassID": "2"}, hasMore=False),
        ]
        self.assertEqual(len(read_results(self.auth, "B")), 2)

    def test_different_lab_sections_are_not_duplicates(self):
        self.get.return_value = page(
            {"teachingClassID": "X", "testTeachingClassID": "001"},
            {"teachingClassID": "X", "testTeachingClassID": "002"},
        )
        rows = read_results(self.auth, "B")
        self.assertEqual([lab_id(row) for row in rows], ["001", "002"])

    def test_missing_duplicate_changed_and_failed_pages_never_return_partial(self):
        row = {"teachingClassID": "001"}
        for last in (
            page(totalCount=2),
            page(row, totalCount=2),
            page({"teachingClassID": "002"}, totalCount=3),
            page({"teachingClassID": "002"}, pageNumber=2),
            response(None, 302),
            requests.Timeout("SYNTHETIC"),
        ):
            with self.subTest():
                self.get.side_effect = [page(row, totalCount=2), last]
                with self.assertRaises(ResultError):
                    read_results(self.auth, "B")

    def test_page_limit(self):
        self.get.return_value = page({"teachingClassId": "1"}, totalRows=2)
        with patch("verification._MAX_PAGES", 1), self.assertRaises(ResultError):
            read_results(self.auth, "B")

    def test_no_request_without_context(self):
        for auth, code, kind in [(None, "B", "01"), (self.auth, " ", "02"), (self.auth, "B", "00")]:
            with self.subTest(), self.assertRaises(ResultError):
                read_results(auth, code, kind)
        self.get.assert_not_called()

    def test_failures_are_sanitized(self):
        bad_json = response(None)
        bad_json.json.side_effect = ValueError("SYNTHETIC")
        for result in (
            requests.ConnectionError("SYNTHETIC"), requests.Timeout("SYNTHETIC"),
            response({"code": "302", "msg": "SYNTHETIC"}),
            response({"code": "1", "loginURL": "SYNTHETIC", "dataList": []}),
            response({"code": "-1", "msg": "SYNTHETIC"}),
            response(None, 403), response(None, 503), bad_json,
        ):
            with self.subTest():
                self.get.side_effect = [result]
                with self.assertRaises(ResultError) as error:
                    read_results(self.auth, "B")
                self.assertNotIn("SYNTHETIC", str(error.exception))

    def test_bad_structure_is_not_empty(self):
        for res in (
            response([]), response({"code": 1}), response({"code": 1, "dataList": {}}),
            page(None), page({"id": "A"}), page({"teachingClassId": False}),
            page({"teachingClassId": "A", "hasTest": "1"}),
            page({"teachingClassID": "A"}, totalPages=2, totalCount=1),
            page({"teachingClassID": "A"}, hasMore="unknown"),
            page(hasNext=True), page(batchCode="C"),
            page({"teachingClassId": "A", "batchCode": "C"}),
            page({"teachingClassId": "A", "teachingClassID": "B"}),
            page({"teachingClassID": "A"}, totalCount=0),
            page(pageSize=0), page(totalCount=-1), page(totalCount="unknown"),
        ):
            with self.subTest(), self.assertRaises(ResultError):
                self.get.return_value = res
                read_results(self.auth, "B")

    def test_strict_identity(self):
        row = {"teachingClassId": "002", "testTeachingClassID": "01"}
        self.assertEqual(class_id(row), "002")
        self.assertTrue(matches(row, "B", "002", "01"))
        self.assertFalse(matches(row, "B", "002"))
        self.assertFalse(matches(row, "B", "2", "01"))
        self.assertFalse(matches(row, "B", "002", "02"))
        self.assertFalse(matches(dict(row, batchCode="A"), "B", "002", "01"))
        self.assertFalse(matches(dict(row, batchCode="B", electiveBatchCode="A"), "B", "002", "01"))
        self.assertFalse(matches({}, "B", ""))
        self.assertFalse(matches({"teachingClassID": "X"}, "B", "X", "LAB"))
        self.assertFalse(matches({"teachingClassID": "X", "hasTest": 1}, "B", "X"))
        self.assertTrue(matches({"teachingClassID": 12}, "B", "12"))


if __name__ == "__main__":
    unittest.main()
