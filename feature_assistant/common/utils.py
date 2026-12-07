"""通用工具。"""

from datetime import UTC, datetime
from uuid import uuid4


def new_id(prefix: str) -> str:
    """生成带业务前缀的字符串主键。"""
    return f"{prefix}_{uuid4().hex}"


def utcnow() -> datetime:
    """
    统一使用「naive UTC」时间。

    SQLite 不保存时区信息，混用 aware/naive 会导致比较报错；
    这里统一去掉 tzinfo，写入与读取都是同一语义的 UTC 时间。
    """
    return datetime.now(UTC).replace(tzinfo=None)


def as_naive_utc(value: datetime) -> datetime:
    """把带时区时间转为 naive UTC；无时区值按 UTC 解释。"""
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)
