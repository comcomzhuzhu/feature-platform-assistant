# Mock 权威特征目录（仅联调）

> **SYNTHETIC 警告**：数据来自 `datasets/feature_csv/*.csv`，标记为
> `SYNTHETIC-仅用于检索联调-非真实业务口径`。`feature_set` 与 `qps` 由
> `feature_id` 哈希确定性生成，**不是真实业务事实**。不得把本服务输出当作
> 真实特征口径对外。

## 启动

```powershell
.\.venv\Scripts\python.exe -m datasets.mock_catalog
# 默认 http://127.0.0.1:8010
```

可选环境变量：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `MOCK_CATALOG_HOST` | `127.0.0.1` | 监听地址 |
| `MOCK_CATALOG_PORT` | `8010` | 监听端口 |
| `MOCK_CATALOG_TOKEN` | 空 | 非空时要求 `Authorization: Bearer <token>` |

CLI 也支持 `--host` / `--port` / `--token` / `--snapshot-version`。

## 端点

- `GET /health`：存活与记录数；
- `POST /api/v1/catalog/features/resolve`：请求体与
  `ai_service/tools/catalog.py` 一致，`refs[]` / `resource_id(s)` /
  `feature_domains` / `as_of` / `top_k`。

响应：

```json
{
  "resolved": [
    {
      "feature_id": "F_USER_CONTENT_CLICK_LIST",
      "feature_name": "user_content_click_list",
      "description": "用户内容点击序列：...",
      "feature_set": "SYNTHETIC_FS_XXXXXXXXXX",
      "qps": 1234,
      "resource_id": "dwd_user_content_click_di",
      "granularity": "user_id",
      "window": "最近100条且近30天",
      "data_type": "ARRAY<BIGINT>",
      "unit": "item_id 序列",
      "doc_url": null,
      "synthetic_fields": ["feature_set", "qps"]
    }
  ],
  "coverage": {
    "complete": true,
    "queried_scopes": ["feature_catalog"],
    "missing_partitions": [],
    "snapshot_version": "mock-catalog-20261210",
    "as_of": "..."
  },
  "synthetic_notice": "feature_set 与 qps 为确定性伪造字段..."
}
```

## 匹配规则

- 按 `_` / `.` / `-` / 空白分词，**token 全命中**才算模糊匹配；
  例：`user_click_list` 命中 `user_content_click_list`；
- 精确匹配 `feature_name` / `feature_id` / `aliases` 优先；
- 最多返回 `top_k`（默认 5，上限 20）条；
- `resource_ids` / `feature_domains` 非空时先过滤再匹配；
- 未命中时 `resolved=[]`，coverage 仍为完整（仅当服务以完整覆盖启动），
  工具据此合法产出 `not_found`。

## 测试场景注入

`create_app(...)` 支持测试参数：`complete=False`（覆盖不足）、
`snapshot_version=""`（快照缺失）、`token="secret"`（401）、
`delay_seconds=0.2`（超时）。不会影响默认启动。
