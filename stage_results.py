"""Read-only cross-check of formal courses and the school's two unsuccessful-course lists."""
from __future__ import annotations

from datetime import datetime
import re

from jnu_auth import CN_TZ
from verification import (ResultError, _batch, _field, _number, _read_source, _text,
                          browser_transport, class_id, lab_id)


def _same_course(row, target):
    return (class_id(row) == target["class_id"]
            or _field(row, "courseNumber", "course_number") == target["course_number"])


def _check_owner(auth, row):
    if (_field(row, "studentCode", "student_code") not in ("", auth.student_code)
            or _field(row, "campus", "campusCode") not in ("", auth.campus)):
        raise ResultError("筛选记录与登录账号或校区不符，暂停补选。")


def _check_identity(row, target):
    if (_field(row, "courseNumber", "course_number") not in ("", target["course_number"])
            or (target.get("term") and _text(row.get("term")) not in ("", target["term"]))
            or _text(row.get("courseName")) not in ("", target["course_name"])
            or _text(row.get("teacherName")) not in ("", target["teacher"])
            or _text(row.get("teachingClassType")) not in ("", "XGXK") or lab_id(row)):
        raise ResultError("目标教学班的课程信息有变化，暂停补选。")


def read_formal(auth, batch: str, target: dict) -> list[dict]:
    """Read the whole roster, including retained formal classes from earlier batches."""
    try:
        transport = browser_transport(auth)
    except ValueError:
        raise ResultError("独立浏览器登录已断开，请重新验证。") from None
    if (not batch or not getattr(auth, "student_code", "") or not getattr(auth, "campus", "")
            or not isinstance(target, dict)
            or not all(isinstance(target.get(k), str) and target[k].strip()
                       for k in ("class_id", "course_number", "course_name", "teacher", "batch_code", "campus"))
            or target["campus"] != auth.campus or batch == target["batch_code"]
            or target.get("student_code", auth.student_code) != auth.student_code
            or not transport):
        raise ResultError("第二阶段目标、登录状态或批次不明确。")
    rows = []
    for row in _read_source(auth, batch, "02", "courseResult.do"):
        _check_owner(auth, row)
        if class_id(row) == target["class_id"]:
            _check_identity(row, target)
        elif not _field(row, "courseNumber", "course_number"):
            raise ResultError("正式课表缺少课程号，无法排除其他班已选。")
        source = _batch(row)
        # A previous wish can be mixed into courseResult.do. Its presence does not
        # establish either a win or a loss. Do not let it authorize another request.
        if source == target["batch_code"] or _text(row.get("chooseVolunteer")) not in ("", "0", "-"):
            if _same_course(row, target):
                raise ResultError("正式课表仍夹带这门课的预选志愿，等待明确筛选结果。")
            continue
        if source and source != batch and _same_course(row, target):
            raise ResultError("这门课的已选记录属于其他轮次，请先核对。")
        rows.append(row)
    return rows


def _notices(auth, batch, flag):
    # Mirrors queryUnSuccessful. The website fetches each list as a single GET.
    params = dict(studentCode=auth.student_code, electiveBatchCode=batch, isRead=flag)
    try:
        data = browser_transport(auth)("unsuccessful.do", params, 9)
    except Exception:
        raise ResultError("落选记录未能完整读取，暂停补选。") from None
    if (not isinstance(data, dict) or _text(data.get("code")) != "1" or data.get("loginURL")
            or not isinstance(data.get("dataList"), list) or _batch(data) not in ("", batch)):
        raise ResultError("落选记录格式或登录状态异常。")
    _check_owner(auth, data)
    rows = data["dataList"]
    if (_number([data], "pageNumber") not in (None, 0)
            or _number([data], "total", "totalCount", "totalRows") not in (None, len(rows))
            or _number([data], "totalPages", "pageCount") not in (None, int(bool(rows)), 1)
            or any(str(data.get(k, "0")).lower() not in ("0", "false") for k in ("hasMore", "hasNext"))):
        raise ResultError("落选记录未返回完整列表。")
    for row in rows:
        if not isinstance(row, dict) or _text(row.get("isRead")) not in ("", flag):
            raise ResultError("落选记录不完整或已变化，稍后复核。")
        _check_owner(auth, row)
    return rows


def _in_screening(value, target):
    def china_time(value):
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(CN_TZ).replace(tzinfo=None) if stamp.tzinfo else stamp

    try:
        stamp = china_time(value)
        start = china_time(target.get("screen_start", "2027-01-02 10:00:00"))
        end = china_time(target.get("screen_end", "2027-01-04 10:00:00"))
        if len(value) == 10:
            return start.date() <= stamp.date() <= end.date()
        return start <= stamp <= end
    except (TypeError, ValueError, OverflowError):
        return False


def _confirmed_miss(row, batch, target):
    _check_identity(row, target)
    reason = _text(row.get("deleteOperateTypeName"))
    return (class_id(row) == target["class_id"] and _text(row.get("courseName")) == target["course_name"]
            and _batch(row) in ("", batch, target["batch_code"])
            and _in_screening(_text(row.get("deleteOperateTime")), target)
            and re.fullmatch(r"(?:通选课|通识教育选修课|通识选修课)?(?:电脑|系统)?(?:随机|自动)?"
                             r"(?:筛选|抽签|抽选)?(?:落选|未中|未选中|未抽中|未通过|未入选)", reason))


def read_notices(auth, batch: str) -> list[dict]:
    return _notices(auth, batch, "0") + _notices(auth, batch, "1")


def inspect_results(auth, batch: str, target: dict, *, notices=None) -> dict:
    """Absence from a list is never proof that a wish lost the draw."""
    try:
        rows = read_formal(auth, batch, target)
        if any(_same_course(r, target) for r in rows):
            return dict(state="selected", rows=rows, detail="正式课表已选同一课程，停止补选。")
        if notices is None:
            notices = read_notices(auth,batch)
        candidates = [r for r in notices if _same_course(r, target)]
        if len(candidates) == 1 and _confirmed_miss(candidates[0], batch, target):
            return dict(state="missed", rows=rows, detail="官网已明确记录本班落选，正式课表未选同课。")
        return dict(state="unknown", rows=rows, detail="尚无明确的本轮落选记录，暂停补选。")
    except (ResultError, ValueError):
        return dict(state="unknown", rows=[], detail="未能核实完整课表和落选记录，暂停补选。")
