# Evidence.observed_at 统一归一化为 naive UTC

## 范围

- `ai_service/contracts/agent.py`：`Evidence.observed_at` 字段校验；
- 关联：`ai_service/retrieval.py`（RAG 命中解析）、`feature_assistant/services/run_service.py`
  （`citations.observed_at` 结算写库）。

## 问题

真实 DeepSeek + 外部 RAG 返回 `ANSWER` 后，app worker 结算时抛出未捕获异常，
run 停在 `RUNNING`，turn 不结束，`verify.sh` 120 秒超时；租约到期重建 attempt 后
稳定复现。app 日志：

```text
asyncpg.exceptions.DataError: invalid input for query argument $14:
datetime.datetime(2026, 12, 5, 9, 14, 26...) (can't subtract offset-naive and offset-aware datetimes)
```

`$14` 是 `citations` INSERT 的 `observed_at` 列。该值来自 Windows RAG `/retrieve`
命中里的时间戳（带时区，如 `+08:00`），先写入 `Evidence.observed_at`，再由
AI-Service JSON 序列化、Session 反序列化后直接写入 `timestamp without time zone` 列。
asyncpg 编码 timestamp 时会与 naive epoch 相减，带时区值直接抛 `DataError`。

pytest 使用 SQLite，不校验时区，且既有结算测试的 `observed_at` 都是 naive，
因此测试全绿、只在 PostgreSQL 生产环境暴露。

## 修改

在共享契约的唯一入口做归一化，RAG 与 catalog 两类外部时间同时覆盖：

```python
@field_validator("observed_at", mode="after")
@classmethod
def _normalize_observed_at(cls, value: datetime) -> datetime:
    """外部检索时间可能带时区；契约统一为 naive UTC，避免写库时被 asyncpg 拒绝。"""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
```

- 带时区值转换为 UTC 后去掉 tzinfo；naive 值保持不变。
- 不改变 JSON Schema（仅运行期校验），不影响既有契约 golden fixture。

## 数据契约与不变式

- 维持 `CONTRACT_VERSION = "2026-12-05"`：字段类型未变，仅明确「时间统一 naive UTC」的
  既有约定由校验器强制执行。
- 不涉及数据库 schema、迁移、枚举或状态机。
- 已处于 `RUNNING` 的历史 run 不需要手工清理：租约到期后由 worker 重建 attempt，
  部署本修复后同一问题会正常结算。

## 验证

新增回归测试 `tests/test_agent_contracts.py::test_evidence_observed_at_normalizes_aware_datetime_to_naive_utc`：

- `2026-12-05T09:14:26+08:00` → `2026-12-05T01:14:26`（naive）；
- JSON 往返后仍为 naive，覆盖 AI-Service → Session 跨进程路径；
- naive 输入保持原值。

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests ai_service
.\.venv\Scripts\python.exe -m pytest
```

结果：ruff 全绿，`451 passed`。

## 限制

- 仅覆盖 `Evidence.observed_at`；`AgentRequest.deadline_at` 等不落库的 datetime 不做转换。
- 线上仍为 `AUTH_MODE=dev_header`，本次修复不改变鉴权与渠道行为。
