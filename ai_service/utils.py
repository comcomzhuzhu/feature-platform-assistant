"""AI-Service 自有时间与 ID 工具，不依赖 Session Service 包。"""

from datetime import UTC, datetime
from uuid import uuid4


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)
