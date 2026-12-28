"""只用工作台当前会话读取课程。快照完整才替换，模糊选项留待核对。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

import requests

from jnu_auth import BASE_URL, AuthContext, get_selectable_batches
from plan_guard import lab_id
from runtime_paths import data_dir
from verification import browser_transport

BASE_DIR = data_dir(__file__)
CATALOG_FILE = str(BASE_DIR / "courses_catalog.json")
TEXT_OUT_FILE = str(BASE_DIR / "selectable_courses.txt")
_WRITE_LOCK = threading.Lock()
_CATEGORIES = {
    "FANKC": ("displayFANKC", "programCourse.do"),
    "XGXK": ("displayXGXK", "publicCourse.do"),
    "TJKC": ("displayTJKC", "recommendedCourse.do"),
    "TYKC": ("displayTYKC", "publicCourse.do"),
    "QXKC": ("displayALLKC", "publicCourse.do"),
}


def _text(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return str(value).strip()


def _flag(value):
    if value in ("1", True, "true"):
        return True
    if value in ("0", False, "false"):
        return False
    return None


def _parse_time_str(item):
    text = _text(item.get("teachingPlace"))
    if text and ("星期" in text or "周" in text):
        return text
    parts = []
    for t in item.get("teachingTimeList") or []:
        if not isinstance(t, dict):
            return "未安排"
        day = _text(t.get("dayOfWeek"))
        if len(day) != 1 or day not in "1234567":
            return "未安排"
        weeks = _text(t.get("weekName"))
        if "周" not in weeks:
            weeks += "周"
        parts.append(f"{weeks} 星期{'一二三四五六日'[int(day)-1]} 第{t.get('beginSection')}-第{t.get('endSection')}节")
    return "，".join(parts) or text or "未安排"


def _term(batch):
    return _text(batch.get("term")) or _text(batch.get("termName")) or _text(batch.get("semesterName"))


def _standard_batch(batch, student):
    """All menus in _CATEGORIES query the standard program. FXKC is separate."""
    b = dict(batch)
    raw = b.get("isMajor")
    if raw in (None, ""):
        raw = student.get("isMajor")
    major = _text(raw)
    if raw in (None, ""):
        major = "1"
    b["isMajor"] = major
    return b


def _class_flag(raw, tc, nested, batch, reasons):
    sources = (tc, raw) if nested else (tc,)
    flags = [_flag(x["canSelect"]) for x in sources if x.get("canSelect") not in (None, "")]
    if None in flags or len(set(flags)) > 1:
        reasons.append("教学班可选标记异常或不一致")
        return None
    if False in flags:
        return False
    if any(_flag(x.get(k)) is True for x in sources for k in ("isChoose", "inQuene")):
        return False
    if nested and batch.get("typeCode") == "02" and _flag(raw.get("selected")) is True:
        return False
    return True if flags else None


def confirm_eligibility(auth, row):
    """A cached decision cannot authorize an application after a rule change."""
    request = browser_transport(auth)
    if not request or row["campus"] != str(auth.campus):
        return False
    try:
        reply = request("canchoose", dict(teachingClassId=row["class_id"],
                                          electiveBatchCode=row["batch_code"]), 8)
    except (ValueError, TimeoutError, OSError):
        return False
    return (isinstance(reply, dict) and reply.get("code") == "1"
            and reply.get("canSelect") == "1" and reply.get("isMajor") == row["is_major"]
            and reply.get("teachingClassType") == row["teaching_class_type"])


def _check_missing(auth, courses, cancelled=None):
    """Read the school's per-student check once per unresolved class.
    Never infer permission from an open batch, remaining seats or HTTP success.
    """
    request = browser_transport(auth)
    if request is None:
        return
    last = 0.0
    for row in courses.values():
        if (row["can_select"] != "" or row["review_reasons"] != ["缺少可选标记"]
                or row["campus"] != str(auth.campus) or row.get("variants")):
            continue
        if row["is_conflict"] is True:
            row.update(can_select="0", review_reasons=[], eligibility_source="conflict")
            continue
        if cancelled is not None and cancelled.is_set():
            raise ValueError("已停止核对")
        # Serialize and stop on transport failure rather than retrying.
        wait = last + 0.35 - time.monotonic()
        if wait > 0:
            if cancelled is None:
                time.sleep(wait)
            elif cancelled.wait(wait):
                raise ValueError("已停止核对")
        last = time.monotonic()
        try:
            reply = request("canchoose", dict(teachingClassId=row["class_id"],
                                             electiveBatchCode=row["batch_code"]), 8)
        except (ValueError, TimeoutError, OSError):
            break
        if not isinstance(reply, dict) or reply.get("code") != "1":
            break
        verdict = reply.get("canSelect")
        kind = reply.get("teachingClassType")
        menus = [row["teaching_class_type"], *row.get("also_listed", [])]
        if (verdict not in ("0", "1") or reply.get("isMajor") != row["is_major"]
                or kind not in menus):
            continue
        if kind != row["teaching_class_type"]:
            # Use the menu confirmed by the school for identical cross-listings.
            row["also_listed"] = sorted(set(menus) - {kind})
            row["teaching_class_type"] = kind
        row.update(can_select=verdict, review_reasons=[], eligibility_source="canchoose")


def _flatten_course_item(raw_item, batch, teaching_class_type):
    if not isinstance(raw_item, dict):
        raise ValueError("课程条目格式异常，已保留原目录")
    nested = raw_item.get("tcList")
    if nested is not None and not isinstance(nested, list):
        raise ValueError("教学班列表格式异常，已保留原目录")
    rows = []
    for tc in nested or [raw_item]:
        if not isinstance(tc, dict):
            raise ValueError("教学班信息无法读取，已保留原目录")
        cid = _text(tc.get("teachingClassID")) or _text(tc.get("teachingClassId"))
        if not cid:
            raise ValueError("返回的教学班缺少班号，已保留原目录")

        def field(key):
            return _text(tc.get(key)) or _text(raw_item.get(key))

        reasons = []
        if _text(tc.get("teachingClassId")) not in ("", cid):
            reasons.append("教学班编号不一致")
        number = field("courseNumber")
        if nested and _text(raw_item.get("courseNumber")) not in ("", number):
            reasons.append("课程号与所属课程不一致")
        if any(field(k) not in ("", batch.get("code")) for k in ("electiveBatchCode", "batchCode")):
            reasons.append("所属批次与查询不一致")
        if field("teachingClassType") not in ("", teaching_class_type):
            reasons.append("课型与查询不一致")
        if field("isMajor") and _text(batch.get("isMajor")) not in ("", field("isMajor")):
            reasons.append("主辅修标记与批次不一致")
        if nested and _text(tc.get("isMajor")) and _text(raw_item.get("isMajor")) not in ("", field("isMajor")):
            reasons.append("主辅修标记与课程不一致")
        term = _term(tc) or _term(raw_item) or _term(batch)
        if _term(batch) and term != _term(batch):
            reasons.append("所属学期与批次不一致")

        candidates = tc.get("testClasses", raw_item.get("testClasses")) or []
        if not isinstance(candidates, list):
            reasons.append("实验班列表无法核实")
            candidates = []
        options = []
        for opt in candidates:
            if not isinstance(opt, dict):
                reasons.append("实验班信息无法核实")
                continue
            candidate = _text(opt.get("testTeachingClassID") or opt.get("testTeachingClassId") or opt.get("id"))
            if candidate:
                options.append(candidate)
            else:
                reasons.append("实验班候选缺少班号")
        ids = {_text(tc.get(key)) for key in ("testTeachingClassID", "testTeachingClassId")} - {""}
        if nested and (raw_item.get("testTeachingClassID") or raw_item.get("testTeachingClassId")):
            reasons.append("课程层级存在实验班，需核对与本教学班的绑定")
        bound = next(iter(ids)) if len(ids) == 1 else ""
        has_test = _flag(tc.get("hasTest", raw_item.get("hasTest")))
        if options or ids:
            if has_test is False:
                reasons.append("实验课标记与班号矛盾")
            has_test = True
        allowed = _class_flag(raw_item, tc, nested, batch, reasons)
        campus = field("campus") or field("campusCode") or _text(batch.get("campus") or batch.get("campusCode"))
        if field("campusCode") not in ("",campus):
            reasons.append("校区编号不一致")
        course = dict(
            class_id=cid, course_number=number, course_name=field("courseName"),
            teacher=field("teacherName") or "未安排", credit=field("credit"),
            nature=field("courseNatureName") or field("publicCourseTypeName"),
            department=field("departmentName"), campus=campus, campus_name=field("campusName"),
            capacity=tc.get("classCapacity"), selected=tc.get("numberOfSelected"),
            is_full=_flag(tc.get("isFull")), is_conflict=_flag(tc.get("isConflict", raw_item.get("isConflict"))),
            can_select="" if allowed is None else str(int(allowed)), has_test=has_test,
            test_class_id=bound, test_class_ids=options,
            time_place=_parse_time_str(tc), exam_time=field("examTime"), ext_info=field("extInfo"),
            batch_code=_text(batch.get("code")), batch_name=_text(batch.get("name")),
            batch_type=_text(batch.get("typeCode")), batch_begin_time=batch.get("beginTime") or "",
            teaching_class_type=teaching_class_type, term=term,
            is_major=field("isMajor") or _text(batch.get("isMajor")), review_reasons=reasons,
        )
        for k, label in (("course_number", "课程号"), ("course_name", "课程名"), ("campus", "校区"),
                         ("credit", "学分"), ("batch_code", "批次"), ("batch_type", "批次类型"),
                         ("can_select", "可选标记"), ("has_test", "实验课标记"), ("is_conflict", "冲突标记")):
            if course[k] in ("", None):
                reasons.append("缺少" + label)
        if has_test and not lab_id(course):
            reasons.append("实验班尚未明确指定")
        if course["is_major"] not in ("0", "1"):
            reasons.append("主辅修标记不明确")
        if course["time_place"] == "未安排":
            reasons.append("缺少上课时间")
        rows.append(course)
    return rows


def _scan_session(auth):
    return nullcontext() if browser_transport(auth) is not None else requests.Session()


def fetch_category(session: requests.Session | None, auth: AuthContext, batch, endpoint, teaching_class_type,
                   query_content="", campus_filter=None, page_size=100, max_pages=50, *, cancelled=None):
    """任何缺页或不可识别响应都中止扫描，totalCount 按展开前的课程条目统计。"""
    request = browser_transport(auth)
    if request is not None and (teaching_class_type not in _CATEGORIES or
                                endpoint != _CATEGORIES[teaching_class_type][1]):
        raise ValueError("课程查询接口与课型不匹配")
    data = dict(studentCode=auth.student_code, campus=auth.campus if campus_filter is None else campus_filter,
                electiveBatchCode=batch["code"], teachingClassType=teaching_class_type,
                checkConflict="2", checkCapacity="2", queryContent=query_content)
    if _text(batch.get("isMajor")) in ("0", "1"):
        data["isMajor"] = _text(batch["isMajor"])
    collected, seen = [], set()
    total, count = None, 0
    for page in range(max_pages):
        if cancelled is not None and cancelled.is_set():
            raise ValueError("已停止核对")
        qs = dict(data=data, pageSize=str(page_size), pageNumber=str(page), order="")
        payload = {"querySetting": json.dumps(qs, separators=(",", ":"))}
        try:
            if request is not None:
                body = request(endpoint, payload, 15)
            else:
                resp = session.post(f"{BASE_URL}/elective/{endpoint}", data=payload,
                                    timeout=15, allow_redirects=False)
                if resp.status_code != 200:
                    raise ValueError()
                body = resp.json()
        except Exception:
            raise ValueError(f"{teaching_class_type} 第 {page + 1} 页读取失败，已保留原目录") from None
        if not isinstance(body, dict) or str(body.get("code")) != "1":
            raise ValueError("课程查询未成功，请核对登录状态，已保留原目录")
        entries, number = body.get("dataList"), _text(body.get("totalCount"))
        if not isinstance(entries, list) or not number.isdecimal():
            raise ValueError("缺少课程列表或总数，已保留原目录")
        if "pageNumber" in body and _text(body["pageNumber"]) != str(page):
            raise ValueError("课程页码不一致，已保留原目录")
        if total is not None and int(number) != total:
            raise ValueError("扫描期间课程总数发生变化，已保留原目录")
        total = int(number)
        count += len(entries)
        if count > total or not entries and count < total:
            raise ValueError("课程分页数量不符，已保留原目录")
        page_rows = []
        for entry in entries:
            page_rows.extend(_flatten_course_item(entry, batch, teaching_class_type))
        keys = {(c["class_id"], c["test_class_id"]) for c in page_rows}
        if seen & keys:
            raise ValueError("课程分页重复，已保留原目录")
        seen.update(keys)
        collected.extend(page_rows)
        if count == total:
            return collected
        time.sleep(0.08)
    raise ValueError("课程目录被截断，已保留原目录")


def refresh_targets(auth, student, targets, cancelled):
    """开选后只读复核确认过的班，按批次和课型合并查询，不读写本地目录。"""
    queries = {}
    for cid, row in targets.items():
        kind = row["teaching_class_type"]
        # 通选和全校目录较大，沿用已有的课程关键词查询。
        query = "Y," + row["course_name"] if kind in ("XGXK", "QXKC") else ""
        queries.setdefault((row["batch_code"], kind, query), set()).add(cid)

    batches = get_selectable_batches(student)
    found = {}
    with _scan_session(auth) as session:
        for (code, kind, query), expected in queries.items():
            matches = [b for b in batches if _text(b.get("code")) == code]
            if len(matches) != 1 or kind not in _CATEGORIES:
                raise ValueError("开选后批次或课型无法核实，未提交")
            show, endpoint = _CATEGORIES[kind]
            b = _standard_batch(matches[0], student)
            if _flag(b.get(show)) is not True:
                raise ValueError("开选后课型已不可查询，未提交")
            b["term"] = _term(b) or _term(student)
            b["campus"] = _text(b.get("campus") or b.get("campusCode")) or auth.campus
            if session is not None:
                session.headers.clear()
                session.headers.update(auth.build_headers(b["typeCode"]))
            rows = fetch_category(session, auth, b, endpoint, kind, query, cancelled=cancelled)
            for row in rows:
                cid = row["class_id"]
                if cid in expected:
                    if cid in found:
                        raise ValueError(f"开选后教学班 {cid} 不唯一，未提交")
                    found[cid] = row
    if found.keys() != targets.keys():
        raise ValueError("开选后未能查全已确认的主备班，未提交，请更新目录")
    _check_missing(auth, found, cancelled)
    return found


def _index(rows):
    grouped = {}
    for row in rows:
        grouped.setdefault(row["class_id"], []).append(row)
    result = {}
    for cid, variants in grouped.items():
        # The same section can also appear under recommendations and the
        # university-wide listing. Prefer the program entry only on exact agreement.
        only = {v["teaching_class_type"] for v in variants}
        def identity(v):
            return {k: val for k, val in v.items() if k not in ("teaching_class_type", "also_listed")}
        if len(variants)>1 and all(identity(v)==identity(variants[0]) for v in variants):
            if len(only)==1:
                variants=variants[:1]
            elif "FANKC" in only and only <= {"FANKC", "TJKC", "QXKC"}:
                primary=next(v for v in variants if v["teaching_class_type"]=="FANKC")
                variants=[dict(primary,also_listed=sorted(only-{"FANKC"}))]
        if len(variants) == 1:
            result[cid] = variants[0]
        else:
            first = variants[0]
            result[cid] = dict(first, variants=variants, can_select="",
                               review_reasons=[*first["review_reasons"], "同班号存在多个批次、课型或实验班记录，请核对"])
    return result


def _scoped_merge(old, fresh):
    """关键词查询只能与相同账号、校区和批次快照合并，未知学期还须有明确的起止时间。"""
    if not isinstance(old, dict) or old.get("complete") is not True or not isinstance(old.get("courses"), dict):
        return
    if any(old.get(k) != fresh[k] for k in ("student", "batches", "scope")):
        return
    if not all(b["term"] or (b["begin_time"] and b["end_time"]) for b in fresh["batches"]):
        return
    def origin(c):
        return c.get("batch_code"), c.get("teaching_class_type")

    courses = fresh["courses"]
    for cid, prev in old["courses"].items():
        if not isinstance(prev, dict) or prev.get("class_id") != cid:
            continue
        if cid not in courses:
            courses[cid] = prev
            continue
        next_row = courses[cid]
        candidates = next_row.get("variants") or [next_row]
        current = {origin(c) for c in candidates}
        others = [c for c in (prev.get("variants") or [prev]) if origin(c) not in current]
        if others:
            courses[cid] = _index(candidates + others)[cid]


def _atomic_write(path, text):
    path = Path(path)
    f = tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8", suffix=".tmp")
    temporary = Path(f.name)
    try:
        with f:
            f.write(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def scan_all(source="auto", cdp_port=9222, include_qxkc=False, keyword="", all_campus=False, *,
             session_auth=None, session_student=None):
    """保留旧参数位置，但不再主动认证、切换账号或读取备用凭据。"""
    auth, student = session_auth, session_student
    if not auth or not isinstance(student, dict) or not auth.student_code or not auth.campus:
        raise ValueError("请先在工作台完成登录核对")
    if _text(student.get("code")) != auth.student_code or _text(student.get("campus")) != auth.campus:
        raise ValueError("账号或校区与当前会话不符，已取消扫描")
    batches = get_selectable_batches(student)
    if not batches:
        raise ValueError("没有可选批次，已保留原目录")
    metadata, ordered, codes = [], [], set()
    with _scan_session(auth) as session:
        for raw in batches:
            b = dict(raw)
            b["code"], b["typeCode"] = _text(b.get("code")), _text(b.get("typeCode"))
            b = _standard_batch(b, student)
            if not all_campus and not _text(b.get("campus") or b.get("campusCode")):
                b["campus"] = auth.campus
            b["term"] = _term(b) or _term(student)
            if not b["code"] or b["code"] in codes or not b["typeCode"]:
                raise ValueError("批次编号或类型不明确，已保留原目录")
            codes.add(b["code"])
            metadata.append(dict(code=b["code"], name=_text(b.get("name")), type_code=b["typeCode"],
                                 type_name=_text(b.get("typeName")), begin_time=b.get("beginTime") or "",
                                 end_time=b.get("endTime") or "", term=_term(b), is_major=b["isMajor"],
                                 campus=_text(b.get("campus") or b.get("campusCode"))))
            if session is not None:
                session.headers.clear()
                session.headers.update(auth.build_headers(b["typeCode"]))
            tasks = ["FANKC", "XGXK"]
            if not keyword:
                tasks.extend(["TJKC", "TYKC"])
            if keyword or include_qxkc:
                tasks.append("QXKC")
            for kind in tasks:
                show, endpoint = _CATEGORIES[kind]
                if _flag(b.get(show)) is not True:
                    continue
                query = f"Y,{keyword}" if keyword and kind in ("XGXK", "QXKC") else keyword
                ordered.extend(fetch_category(session, auth, b, endpoint, kind, query,
                                              "" if all_campus else auth.campus))
    if not ordered:
        raise ValueError("当前筛选范围没有教学班，已保留原目录")
    catalog = _index(ordered)
    _check_missing(auth, catalog)
    payload = dict(updated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   student=dict(code=auth.student_code, campus=auth.campus,
                                campus_name=_text(student.get("campusName"))),
                   batches=metadata, courses=dict(catalog), complete=True, incomplete_reasons=[],
                   scope=dict(all_campus=bool(all_campus), term=_term(student)), filtered=bool(keyword))
    with _WRITE_LOCK:
        if keyword:
            try:
                old = json.loads(Path(CATALOG_FILE).read_text("utf-8-sig"))
            except (FileNotFoundError, ValueError):
                old = None
            _scoped_merge(old, payload)
        lines = [f"课程目录 {payload['updated_at']}，共 {len(payload['courses'])} 个教学班"]
        for c in payload["courses"].values():
            note = "，".join(c.get("review_reasons") or [])
            lines.append(f"{c['class_id']}  {c['course_name']}  {c['teacher']}  {c['time_place']}  {note}")
        serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2)
        _atomic_write(TEXT_OUT_FILE, "\n".join(lines))
        _atomic_write(CATALOG_FILE, serialized)
    return catalog, ordered
