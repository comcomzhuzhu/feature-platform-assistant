"""目标态契约的公共基类与时间约束。

契约唯一真源见 ``docs/agent-runtime-selection.md`` §4。本模块只放被
Request / Understanding / ExecutionPlan / Evidence / Claim / Outcome / Event
共同依赖的基类与工具函数，不含任何业务逻辑。
"""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict

CONTRACT_VERSION = "2026-12-10"


class ContractModel(BaseModel):
    """目标态契约基类：禁止未声明字段，字符串自动去首尾空白。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def normalize_naive_utc(value: datetime) -> datetime:
    """把带时区时间归一为 naive UTC；naive 输入原值返回。

    PostgreSQL ``timestamp without time zone`` 只接受 naive 值；外部检索与
    上游服务可能传入带时区时间，必须在契约边界统一归一。
    """

    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
