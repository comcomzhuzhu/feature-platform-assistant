# JWT 身份识别（2026-12-04）

> 状态：已实现并测试；只做身份识别，不做角色/资源限制。
> 范围：Session Service HTTP 入口；飞书渠道与内部服务间 token 不走 JWT。

## 1. 范围与行为

- 新增 `AUTH_MODE=jwt`：从 `Authorization: Bearer <token>` 校验 HS256 JWT，`sub` 作为 `user_id`。
- 保留 `dev_header`（`X-User-Id`）与 `disabled`（固定 `DEV_USER_ID`）模式。
- JWT 模式下不读取 `X-User-Id`，避免伪造头绕过令牌。
- 校验 `exp` 与 `sub`；签名错误、过期、缺失、格式错误统一 `401`。
- 不做角色、租户或资源 ACL 限制；所有用户仍使用同一套默认 Agent 权限码/来源范围。

## 2. 公开接口

### POST /api/v1/auth/token

本地联调签发端点，仅在 `AUTH_MODE=jwt` 且 `JWT_ISSUE_ENABLED=true` 时开放，否则 `404`。

请求：

```json
{"user_id": "algo-a"}
```

响应：

```json
{"access_token": "<jwt>", "token_type": "bearer", "expires_in": 3600}
```

业务接口使用：

```
Authorization: Bearer <jwt>
```

### 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AUTH_MODE` | `dev_header` | 可选 `jwt` / `dev_header` / `disabled` |
| `JWT_SECRET` | 空 | HS256 签名密钥；`AUTH_MODE=jwt` 且生产环境为空时拒绝启动 |
| `JWT_ALGORITHM` | `HS256` | 当前只支持 HS256 |
| `JWT_EXPIRE_SECONDS` | `3600` | 令牌有效期 |
| `JWT_ISSUE_ENABLED` | `false` | 是否开放本地签发端点；生产建议关闭，由 SSO 签发 |

## 3. 数据契约

JWT payload 只包含：

- `sub`：user_id（必填，非空）；
- `iat`：签发时间；
- `exp`：过期时间（必填，PyJWT 校验）。

不解码角色、租户或权限声明；这些字段出现也不会被信任。

## 4. 安全边界

- 生产 `AUTH_MODE=jwt` 且缺 `JWT_SECRET` 时启动失败。
- `JWT_ISSUE_ENABLED=true` 等价于“任何人可换取任意 user_id 的 token”，只允许本地/测试使用；生产示例默认关闭。
- 不把 token 写入日志、事件或响应以外的位置。
- 内部服务间仍使用独立的 `INTERNAL_SERVICE_TOKEN`，不接受用户 JWT。

## 5. 限制

1. 角色与资源级 ACL 未实现；JWT 只解决“是谁”，不解决“能看什么”。
2. 未接入公司 SSO / JWKS / RS256；当前为共享 HS256 密钥的简单流程。
3. 无刷新令牌、撤销列表与多租户声明。

## 6. 实测状态

- `ruff check feature_assistant ai_service tests`：通过。
- `pytest -q`：256 passed（新增 JWT 签发、解码、伪造头忽略、缺失/非法/过期 token、签发关闭、缺密钥 503 用例）。
