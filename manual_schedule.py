"""本机手动课表。与目录、选课方案、提交记录分开保存。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from aiohttp import web


_PERIODS = {"panyu": 12, "zhuhai": 13}
_LIMITS = {"name": 120, "teacher": 100, "room": 160, "weeks": 160, "from": 5, "to": 5}
_FIELDS = set(_LIMITS) | {"day", "start", "end"}
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_WEEKS = re.compile(r"([0-9]{1,2})(?:-([0-9]{1,2}))?")


def _validate(data):
    if (not isinstance(data, dict) or data.keys() != {"campus", *_PERIODS}
            or data["campus"] not in ("panyu", "zhuhai")):
        raise ValueError("课表数据不完整或校区无效")
    for campus, last in _PERIODS.items():
        rows = data[campus]
        if not isinstance(rows, list) or len(rows) > 200:
            raise ValueError("每个校区最多保存 200 条课程安排")
        for row in rows:
            if not isinstance(row, dict) or row.keys() != _FIELDS:
                raise ValueError("课程信息不完整或含有未知字段")
            for key, limit in _LIMITS.items():
                value = row[key]
                if (not isinstance(value, str) or len(value) > limit
                        or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value)):
                    raise ValueError("课程文字过长或格式无效")
            if not row["name"].strip():
                raise ValueError("请填写课程名称")
            if (any(type(row[k]) is not int for k in ("day", "start", "end"))
                    or not 0 <= row["day"] <= 6 or not 1 <= row["start"] <= row["end"] <= last):
                raise ValueError("请核对星期和所在校区的上课节次")
            for part in row["weeks"].split(","):
                match = _WEEKS.fullmatch(part)
                if not match or not 1 <= int(match[1]) <= int(match[2] or match[1]) <= 53:
                    raise ValueError("请填写第 1 至 53 周内的周次，例如 1-8,10,12")
            start, end = row["from"], row["to"]
            if (start or end) and not (_CLOCK.fullmatch(start) and _CLOCK.fullmatch(end) and start < end):
                raise ValueError("请同时填写上课和下课时间，且下课晚于上课")


def _distinct(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("课表包含重复字段")
    return obj


def _read(path):
    try:
        book = json.loads(path.read_text("utf-8"), object_pairs_hook=_distinct)
        if not isinstance(book, dict):
            raise ValueError()
        for key, entry in book.items():
            if (not re.fullmatch("[a-f0-9]{64}", key) or not isinstance(entry, dict)
                    or entry.keys() != {"serial", "data"} or type(entry["serial"]) is not int
                    or entry["serial"] < 1):
                raise ValueError()
            _validate(entry["data"])
        return book
    except FileNotFoundError:
        return {}
    except (ValueError, OSError, RecursionError):
        raise web.HTTPInternalServerError(text="本机课表文件无法读取，已保留原文件") from None


def _write(path, book):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as stream:
            tmp = Path(stream.name)
            json.dump(book, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(path)
    except OSError:
        if tmp:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        raise web.HTTPInternalServerError(text="本机课表保存失败，请检查目录权限和磁盘空间") from None


def _revision(key, entry):
    # Include the account even before its first save, and the serial even after undo.
    raw = json.dumps([key, entry], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def register_manual(app, path, scope):
    path = Path(path)

    async def manual(request):
        if request.method == "PUT":
            try:
                body = json.loads(await request.read(), object_pairs_hook=_distinct)
                if not isinstance(body, dict) or not isinstance(body.get("revision"), str):
                    raise ValueError("请重新打开手动课表再保存")
                revision = body.pop("revision")
                _validate(body)
            except (json.JSONDecodeError, UnicodeError, RecursionError):
                raise web.HTTPBadRequest(text="课表数据格式无效") from None
            except ValueError as exc:
                raise web.HTTPBadRequest(text=str(exc)[:100]) from None

        # The launcher holds a per-directory instance lock. Do not yield between
        # resolving the current account, checking the revision and replacing the file.
        key = hashlib.sha256(scope(request).encode()).hexdigest()
        book = _read(path)
        entry = book.get(key, dict(serial=0, data=dict(campus="zhuhai", panyu=[], zhuhai=[])))
        if request.method == "PUT":
            if revision != _revision(key, entry):
                raise web.HTTPConflict(text="课表或登录账号已变化，请重新打开手动课表再编辑")
            book[key] = entry = dict(serial=entry["serial"] + 1, data=body)
            _write(path, book)
        return web.json_response(dict(revision=_revision(key, entry), **entry["data"]))

    app.router.add_get("/api/manual", manual, allow_head=False)
    app.router.add_put("/api/manual", manual)
