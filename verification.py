"""只读核验。01 的记录代表预选志愿，不能用作最终录取证明。"""

from __future__ import annotations

from inspect import getattr_static
import time

import requests

import jnu_auth


class ResultError(Exception):
    """查询不能确定结果时交给界面显示，不携带原始响应或认证数据。"""


_PAGE_SIZE = 50
_MAX_PAGES = 100
_PUBLIC = "publicCourseResult.do"
_ENDPOINTS = {"01": ("volunteerResult.do", _PUBLIC), "02": ("courseResult.do",)}


def browser_transport(auth):
    """Only use an explicitly bound bridge, never a dynamically fabricated attribute."""
    if getattr_static(auth, "browser_request", None) is not None:
        request = getattr(auth, "browser_request", None)
        if callable(request):
            return request
    if getattr(auth, "source", None) == "edge":
        raise ValueError("学校标签页已断开，请重新验证")
    return None


def _text(value) -> str:
    if value is None:
        return ""
    if type(value) not in (int, str):
        raise ResultError("结果中的编号格式异常，请到教务系统核实。")
    return str(value).strip()


def _field(row: dict, *keys: str) -> str:
    if not isinstance(row, dict):
        raise ResultError("无法识别选课结果行。")
    values = {_text(row.get(k)) for k in keys} - {""}
    if len(values) > 1:
        raise ResultError("同一结果行的编号字段互相矛盾，请人工核对。")
    return next(iter(values), "")


def class_id(row) -> str:
    # 普通 id 可能是志愿记录的主键，不能当作教学班号。
    return _field(row, "teachingClassID", "teachingClassId", "class_id")


def lab_id(row) -> str:
    lab = _field(row, "testTeachingClassID", "testTeachingClassId", "test_class_id")
    if not lab and str(row.get("hasTest", row.get("has_test", ""))).lower() in ("1", "true"):
        raise ResultError("结果标记含实验班但缺少实验班号，请人工核对。")
    return lab


def _batch(row) -> str:
    return _field(row, "electiveBatchCode", "batchCode", "batch_code")


def matches(row, batch_code: str, cid: str, lab: str = "", *, number: str = "") -> bool:
    """仅用于已按批次查询的结果。未指定实验班时也必须严格匹配空值。"""
    try:
        batch, target = _text(batch_code), _text(cid)
        return bool(batch and target and _batch(row) in ("", batch)
                    and (not number or _field(row, "courseNumber", "course_number") in ("", _text(number)))
                    and class_id(row) == target and lab_id(row) == _text(lab))
    except ResultError:
        return False


def _read_http(auth, kind, endpoint, params):
    url = f"{jnu_auth.BASE_URL}/elective/{endpoint}"
    try:
        response = requests.get(url, params=params, headers=auth.build_headers(kind),
                                timeout=(3.05, 6), allow_redirects=False)
    except requests.Timeout:
        raise ResultError("查询选课结果超时，请稍后核验。") from None
    except Exception:
        # 请求异常通常附带包含学号的完整 URL。
        raise ResultError("无法连接选课系统，结果待核验。") from None
    if response.status_code in (401, 403) or 300 <= response.status_code < 400:
        raise ResultError("登录失效或无权读取结果，请本人重新登录后核验。")
    if response.status_code != 200:
        raise ResultError("选课结果查询失败，未取得完整课表。")
    try:
        return response.json()
    except (ValueError, requests.RequestException):
        raise ResultError("选课结果格式异常，请核对登录状态。") from None


def _get_page(auth, batch: str, kind: str, endpoint: str, page: int) -> dict:
    params = {
        "studentCode": auth.student_code,
        "electiveBatchCode": batch,
        "pageNumber": str(page),
        "pageSize": str(_PAGE_SIZE),
        "timestamp": int(time.time() * 1000),
    }
    try:
        request = browser_transport(auth)
        body = (request(endpoint, params, 9) if request is not None
                else _read_http(auth, kind, endpoint, params))
    except ResultError:
        raise
    except TimeoutError:
        raise ResultError("查询选课结果超时，请稍后核验。") from None
    except Exception:
        raise ResultError("无法通过学校标签页读取结果，请重新验证。") from None
    if not isinstance(body, dict):
        raise ResultError("选课结果格式异常，无法核验。")
    if body.get("loginURL") or str(body.get("code")) in ("302", "401", "403"):
        raise ResultError("登录已失效，请本人重新登录后核验。")
    if str(body.get("code")) != "1":
        raise ResultError("教务系统未确认查询成功，结果待核验。")
    return body


def _number(containers, *keys):
    values = set()
    for obj in containers:
        for key in keys:
            if key not in obj:
                continue
            value = _text(obj[key])
            if not value.isdecimal() or len(value) > 12:
                raise ResultError("选课结果分页信息异常。")
            values.add(int(value))
    if len(values) > 1:
        raise ResultError("选课结果分页信息互相矛盾。")
    return next(iter(values), None)


def _read_source(auth, batch, kind, endpoint):
    """各列表独立校验分页。正式课列表可能夹带其他轮次的通选志愿。"""
    rows = []
    seen = set()
    total = size = pages = None
    expected_next = False
    for page in range(_MAX_PAGES):
        body = _get_page(auth, batch, kind, endpoint, page)
        data = body.get("data")
        root = data if isinstance(data, dict) and "dataList" not in body else body
        items = root.get("dataList", root.get("data"))
        if not isinstance(items, list):
            raise ResultError("无法识别选课结果列表，不能据此判定未选。")
        if expected_next and not items:
            raise ResultError("选课结果缺页，请重新核验。")
        containers = (body, root) if root is not body else (body,)
        if any(_batch(obj) not in ("", batch) for obj in containers):
            raise ResultError("结果页与所查批次不符，请重新核验。")
        number = _number(containers, "pageNumber")
        count = _number(containers, "totalCount", "total", "totalRows")
        limit = _number(containers, "pageSize", "size")
        page_count = _number(containers, "totalPages", "pageCount")
        if number is not None and number != page:
            raise ResultError("选课结果页码不连续，需重新核验。")
        if page_count is not None:
            if (pages is not None and pages != page_count) or (not page_count and items):
                raise ResultError("选课结果总页数异常。")
            pages = page_count
        if count is not None:
            if total is not None and total != count:
                raise ResultError("读取期间结果总数发生变化，请重新核验。")
            total = count
        if limit is not None:
            if limit == 0 or (size is not None and size != limit):
                raise ResultError("选课结果分页大小异常。")
            size = limit

        for row in items:
            cid, lab = class_id(row), lab_id(row)
            if not cid:
                raise ResultError("选课结果缺少教学班号，请人工核对。")
            if _text(row.get("studentCode")) not in ("", _text(auth.student_code)):
                raise ResultError("结果账号与当前登录不符，请重新核验。")
            campus = _text(row.get("campus"))
            if campus and campus != _text(getattr(auth, "campus", None)):
                raise ResultError("结果校区与当前登录不符，请重新核验。")
            if kind == "01" and _batch(row) not in ("", batch):
                raise ResultError("选课结果与所查批次不符，请重新核验。")
            if (cid, lab) in seen:
                raise ResultError("选课结果有重复页或重复教学班，请重新核验。")
            seen.add((cid, lab))
            rows.append(row)

        # 无分页信息时按短页结束。显式的条数、页数和后续页标识必须一致。
        more = set()
        if total is not None:
            if len(rows) > total:
                raise ResultError("选课结果条数超过总数。")
            more.add(len(rows) < total)
        if pages is not None:
            more.add(page + 1 < pages)
        for obj in containers:
            for key in ("hasNext", "hasMore"):
                if key in obj:
                    flag = str(obj[key]).lower()
                    if flag not in ("true", "false", "1", "0"):
                        raise ResultError("选课结果分页标记异常。")
                    more.add(flag in ("true", "1"))
        if len(more) > 1 or (True in more and not items):
            raise ResultError("选课结果缺页或分页信息矛盾。")
        if False in more or (not more and len(items) < (size or _PAGE_SIZE)):
            return rows
        expected_next = True in more
    raise ResultError("选课结果超出分页上限，无法确认完整性。")


def _public_key(row):
    """仅认本人、校区、批次及顺位明确的通选志愿，不能凭异批次就丢弃。"""
    rank = _text(row.get("chooseVolunteer"))
    number = _field(row, "courseNumber", "course_number")
    if (row.get("teachingClassType") != "XGXK" or rank not in ("1", "2", "3")
            or not number or not _batch(row) or not _text(row.get("studentCode"))
            or not _text(row.get("campus"))):
        return None
    return _batch(row), class_id(row), lab_id(row), number, rank


def read_results(auth, batch_code: str, batch_type: str = "02") -> list[dict]:
    """完整读取一个批次的原始行。失败时不返回空列表或部分结果。"""
    batch = _text(batch_code)
    if not batch or not isinstance(batch_type, str) or batch_type not in _ENDPOINTS:
        raise ResultError("选课批次或类型不明确，请重新核对。")
    if not _text(getattr(auth, "student_code", None)):
        raise ResultError("缺少登录信息，请本人重新登录后核验。")

    rows, seen, public = [], set(), {}
    for endpoint in _ENDPOINTS[batch_type]:
        for row in _read_source(auth, batch, batch_type, endpoint):
            source = _batch(row)
            if source and source != batch:
                # courseResult 也会返回通选预选记录。只有公选课表能证实的才排除。
                key = _public_key(row)
                if batch_type != "02" or key is None:
                    raise ResultError("选课结果与所查批次不符，请重新核验。")
                if source not in public:
                    public[source] = {_public_key(r) for r in _read_source(auth, source, "01", _PUBLIC)}
                if key not in public[source]:
                    raise ResultError("跨轮次记录与公选课志愿不符，请重新核验。")
                continue
            identity = class_id(row), lab_id(row)
            if identity in seen:
                raise ResultError("方案志愿与公选课志愿重复，请重新核验。")
            seen.add(identity)
            rows.append(row)
    return rows
