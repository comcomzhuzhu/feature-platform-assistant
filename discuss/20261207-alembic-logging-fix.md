# Alembic 迁移不再禁用应用 logger

## 范围

- `migrations/env.py`
- 关联：`tests/test_agent_client.py` 的日志断言、`feature_assistant/services/agent_client.py`

## 问题

Alembic 的 `fileConfig(config.config_file_name)` 默认 `disable_existing_loggers=True`。
pytest 在进程内执行 `alembic upgrade head` 后，`feature_assistant.*` 已创建的 logger
会被禁用，导致新增的 `agent_client` INFO 日志无法被 `caplog` 捕获，测试失败：

```text
assert "ai_service_request_start run=run-1" in caplog.text
```

## 修改

```python
fileConfig(config.config_file_name, disable_existing_loggers=False)
```

保留 `alembic.ini` 的 root/sqlalchemy/alembic 日志配置，同时不禁用应用自身 logger。

## 影响

- 仅影响进程内执行 Alembic 的场景（pytest、同进程迁移）。
- 生产 `docker/entrypoint.sh` 中迁移是独立进程，日志行为不变。
- 不涉及 schema、迁移 revision 或数据。

## 验证

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests ai_service
.\.venv\Scripts\python.exe -m pytest -q
```

结果：ruff 全绿，`450 passed`。
