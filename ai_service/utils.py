"""AI-Service 自有时间、ID 与模型输出解析工具，不依赖 Session Service 包。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def load_first_json_object(text: str) -> dict[str, Any] | None:
    """从模型自由文本中提取并解析第一个完整顶层 JSON 对象。

    容忍 JSON 前后附带说明文字与 Markdown 代码围栏；按字符串、转义与括号配对
    定位对象边界。只考察最外层对象：被截断的对象内部残片不会被当成结果返回。

    参数：
        text: 模型返回的原始文本。

    返回：
        解析成功的字典；找不到完整对象时返回 ``None``。
    """

    index = 0
    while True:
        start = text.find("{", index)
        if start < 0:
            return None
        end = _object_end(text, start)
        if end is None:
            return None
        try:
            decoded = json.loads(text[start:end])
        except json.JSONDecodeError:
            index = end
            continue
        if isinstance(decoded, dict):
            return decoded
        index = end


def _object_end(text: str, start: int) -> int | None:
    """返回与 ``start`` 处 ``{`` 配对的右括号下标（含）；不配对返回 ``None``。"""

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return None
