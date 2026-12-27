"""共用的离线排课核对。方案、候选和固定课只引用服务器目录中的字符串班号。"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal


_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DAY = r"(?:星期|周)([一二三四五六日天])"
_RANGE = r"\d{1,2}(?:-\d{1,2})?"
_MEETING = re.compile(
    rf"(?<![\d-])({_RANGE}(?:[,、，]{_RANGE})*)周"
    rf"(?:[（(]?([单双])周?[)）]?)?\s*{_DAY}\s*第?(\d{{1,2}})节?(?:-第?(\d{{1,2}}))?节"
)
_EXAM = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")
_DASH = str.maketrans({x: "-" for x in "~至–—～"})


def _identifier(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def lab_id(course: dict) -> str:
    """只有明确指定且无矛盾的绑定有效，候选列表即使只有一个也不代选。"""
    if course.get("variants") or course.get("has_test") in (False, "0"):
        return ""
    ids = [course.get(key) for key in ("test_class_id", "testTeachingClassID", "testTeachingClassId")
           if course.get(key) not in (None, "")]
    if not ids or not all(_identifier(x) and x == ids[0] for x in ids):
        return ""
    options = course.get("test_class_ids", [])
    if not isinstance(options, list) or not all(_identifier(x) for x in options) or (options and ids[0] not in options):
        return ""
    return ids[0]


def _credit(value, label):
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,8})?", text):
        raise ValueError(f"{label}学分缺失或无效")
    return Decimal(text)


def _meetings(text, cid):
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"教学班 {cid} 缺少上课时间，请核对")
    text = text.translate(_DASH)
    matches = list(_MEETING.finditer(text))
    if (not matches or len(matches) != len(re.findall(_DAY, text))
            or re.search(r"待定|未安排|未确定", text)):
        raise ValueError(f"教学班 {cid} 的上课时间无法完整识别")
    # 每周 7 天、每天 12 节。未知周次不能视为没有冲突。
    mask = 0
    for item in matches:
        ranges, parity, day, first, last = item.groups()
        first, last = int(first), int(last or first)
        weeks = set()
        for part in re.split("[,、，]", ranges):
            begin, _, end = part.partition("-")
            begin, end = int(begin), int(end or begin)
            if not 1 <= begin <= end <= 53:
                raise ValueError(f"教学班 {cid} 的上课周次无效")
            weeks.update(w for w in range(begin, end + 1) if not parity or w % 2 == (parity == "单"))
        if not weeks or not 1 <= first <= last <= 12:
            raise ValueError(f"教学班 {cid} 的上课时间无效")
        day_index = "一二三四五六日".index(day.replace("天", "日"))
        slots = ((1 << (last - first + 1)) - 1) << (day_index * 12 + first - 1)
        for week in weeks:
            mask |= slots << ((week - 1) * 84)
    return mask


def _exams(text, cid):
    if text in (None, "", "无考试", "不考试"):
        return []
    if not isinstance(text, str):
        raise ValueError(f"教学班 {cid} 考试时间格式无效")
    text = text.translate(_DASH)
    matches = list(_EXAM.finditer(text))
    if (not matches or len(matches) != len(re.findall(r"\d{4}-\d{1,2}-\d{1,2}", text))
            or 2 * len(matches) != len(re.findall(r"\d+:\d+", text))
            or re.search(r"待定|未安排|未确定", text)):
        raise ValueError(f"教学班 {cid} 考试时间无法完整识别")
    exams = []
    for item in matches:
        day, h1, m1, h2, m2 = item.groups()
        try:
            date.fromisoformat(day)
        except ValueError:
            raise ValueError(f"教学班 {cid} 考试日期无效") from None
        start, end = int(h1)*60 + int(m1), int(h2)*60 + int(m2)
        if max(int(m1), int(m2)) >= 60 or not start < end <= 1440:
            raise ValueError(f"教学班 {cid} 考试时间无效")
        exams.append((day, start, end))
    return exams


def _check_context(catalog, item, cid, fixed):
    if item.get("class_id") != cid:
        raise ValueError(f"教学班 {cid} 的目录索引不一致")
    reasons = item.get("review_reasons") or []
    if fixed:
        # A class already on the student's timetable is never being applied for.
        reasons = [r for r in reasons if r not in ("缺少可选标记", "缺少冲突标记", "主辅修标记不明确")]
    if reasons or item.get("variants"):
        raise ValueError(f"教学班 {cid} 的目录信息不唯一或不完整，需人工核对")
    code = item.get("batch_code")
    batches = catalog.get("batches")
    if not isinstance(batches, list) or not isinstance(code, str) or not code.strip():
        raise ValueError(f"教学班 {cid} 缺少选课批次")
    matched = [b for b in batches if isinstance(b, dict) and b.get("code") == code]
    if len(matched) != 1:
        raise ValueError(f"教学班 {cid} 所属批次缺失或不唯一")
    batch = matched[0]
    if not item.get("batch_type") or item["batch_type"] != batch.get("type_code"):
        raise ValueError(f"教学班 {cid} 的批次类型缺失或不一致")
    if not _identifier(item.get("teaching_class_type")):
        raise ValueError(f"教学班 {cid} 的课型缺失或不明确")
    student = catalog.get("student")
    if not isinstance(student, dict) or not item.get("campus") or item["campus"] != student.get("campus"):
        raise ValueError(f"教学班 {cid} 的校区缺失或不符")
    if batch.get("campus") and batch["campus"] != item["campus"]:
        raise ValueError(f"教学班 {cid} 与批次校区不符")
    if batch.get("term") and batch["term"] != item.get("term"):
        raise ValueError(f"教学班 {cid} 与批次学期不符")
    if item.get("has_test") not in (True, False, "1", "0"):
        raise ValueError(f"教学班 {cid} 的实验课状态未知")
    has_lab = item.get("has_test") in (True, "1")
    if has_lab and not lab_id(item):
        raise ValueError(f"教学班 {cid} 需要明确的实验班号")
    if not has_lab and any(item.get(k) for k in ("test_class_ids", "test_class_id", "testTeachingClassID", "testTeachingClassId")):
        raise ValueError(f"教学班 {cid} 实验班信息矛盾")
    if not fixed:
        if item.get("is_conflict") not in (False, "0"):
            raise ValueError(f"教学班 {cid} 官方冲突状态异常，请核对")
        if item.get("can_select") not in (True, "1"):
            raise ValueError(f"教学班 {cid} 未明确允许选课，请核对资格")


def validate_plan(catalog: dict, groups: list, fixed: list, credit_limit=None, *, live=False) -> None:
    """按组核对所有可达组合。每组互斥，跨组均须兼容，学分按组内最大值计。"""
    courses = catalog.get("courses") if isinstance(catalog, dict) else None
    if not isinstance(courses, dict) or not isinstance(groups, list) or not 1 <= len(groups) <= 100:
        raise ValueError("请先读取课程目录并选择有效课程组")
    if not isinstance(fixed, list) or len(fixed) > 100:
        raise ValueError("固定课清单格式无效")
    if live and (catalog.get("complete") is not True or catalog.get("incomplete_reasons")):
        raise ValueError("目录完整性未确认，请重新读取")
    limit = None if credit_limit in (None, "") else _credit(credit_limit, "上限")
    if limit is not None and limit <= 0:
        raise ValueError("学分上限必须大于零")
    workload = Decimal(0)
    registered, seen, terms = set(), set(), set()
    prior = []
    for index, group in enumerate([[x] for x in fixed] + groups):
        if not isinstance(group, list) or not 1 <= len(group) <= 3:
            raise ValueError("每组须包含一至三个教学班")
        current, numbers, credits = [], set(), []
        for cid in group:
            if not _identifier(cid) or not isinstance(courses.get(cid), dict):
                raise ValueError("教学班号必须是目录中存在的字符串，请重新核对")
            if cid in seen:
                raise ValueError(f"教学班 {cid} 重复")
            seen.add(cid)
            c = courses[cid]
            if live:
                _check_context(catalog, c, cid, index < len(fixed))
            if c.get("term"):
                terms.add(str(c["term"]))
                if len(terms) > 1:
                    raise ValueError("所选课程跨学期，请重新核对")
            if live or "course_number" in c:
                if not _identifier(c.get("course_number")):
                    raise ValueError(f"教学班 {cid} 缺少有效字符串课程号")
                numbers.add(c["course_number"])
            if live or "credit" in c or limit is not None:
                credits.append(_credit(c.get("credit"), f"教学班 {cid} "))
            mask = _meetings(c.get("time_place"), cid) if live or "time_place" in c else 0
            exams = _exams(c.get("exam_time") or c.get("examTime"), cid)
            for other, other_mask, other_exams in prior:
                if mask & other_mask:
                    raise ValueError(f"教学班 {cid} 与 {other} 上课冲突")
                if any(day == day2 and start < end2 and start2 < end
                       for day, start, end in exams for day2, start2, end2 in other_exams):
                    raise ValueError(f"教学班 {cid} 与 {other} 考试冲突")
            current.append((cid, mask, exams))
        if len(numbers) > 1:
            raise ValueError("同组首选与备选必须属于同一课程号")
        if registered & numbers:
            raise ValueError("同一门课不能分组重复选择或与固定课重复")
        registered.update(numbers)
        prior.extend(current)
        workload += max(credits, default=Decimal(0))
    if limit is not None and workload > limit:
        raise ValueError(f"固定课及备选组合最高 {workload} 学分，超过 {limit} 学分上限")
