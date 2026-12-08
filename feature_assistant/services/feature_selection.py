"""特征候选选择 token 的签发、校验与候选摘要。

token 只证明“某个用户在某个会话/澄清轮次选择了某个真实候选”，不携带权限，
也不替代检索 scope/visibility 校验。使用标准库 HMAC-SHA256，密钥由
``INTERNAL_SERVICE_TOKEN`` 派生，避免与服务间 Bearer token 直接复用。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

from feature_assistant.common.errors import AppError

_TOKEN_VERSION = "v1"
_KEY_DOMAIN = b"feature-selection-v1"
_CANDIDATE_FIELDS = (
    "feature_key",
    "resource_id",
    "feature_id",
    "display_name",
    "feature_name",
    "domain",
    "owner",
    "status",
)


class FeatureSelectionError(AppError):
    """选择 token 或候选关系无效；错误码可由 Web/渠道层稳定识别。"""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message, status_code=status_code)
        self.code = code


@dataclass(frozen=True)
class SelectionTokenClaims:
    """验签后的 token claims；仍需与数据库中的原候选核对。"""

    conversation_id: str
    source_turn_id: str
    feature_key: str
    resource_id: str | None
    status: str | None
    candidate_digest: str
    user_id: str
    union_id: str | None = None


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _signing_key(secret: str) -> bytes:
    if not secret or not secret.strip():
        raise FeatureSelectionError(
            "FEATURE_SELECTION_NOT_CONFIGURED",
            "服务未配置 INTERNAL_SERVICE_TOKEN，无法签发或校验特征选择",
            status_code=503,
        )
    return hmac.new(secret.encode("utf-8"), _KEY_DOMAIN, hashlib.sha256).digest()


def candidate_dicts_from_diagnostics(diagnostics: object) -> list[dict[str, Any]]:
    """从历史 run.diagnostics 安全读取对象候选；畸形 JSON 按无候选处理。

    数据库中的 JSON 不保证仍是 dict，列表元素也可能是字符串/数字。选择核对与
    卡片投递都必须先经过此边界，不能直接对任意 JSON 值调用 ``.get``。
    """
    if not isinstance(diagnostics, dict):
        return []
    raw_candidates = diagnostics.get("candidates")
    if not isinstance(raw_candidates, list):
        return []
    return [item for item in raw_candidates if isinstance(item, dict)]


def candidate_digest(candidate: dict[str, Any]) -> str:
    """对用户可见且参与身份判定的字段生成稳定摘要。"""
    payload = {field: candidate.get(field) for field in _CANDIDATE_FIELDS}
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def selection_request_ref(token: str) -> str:
    """同一 token 的稳定幂等键；不把完整 token 存入业务消息。"""
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"fsel_{digest[:40]}"


def issue_selection_token(
    candidate: dict[str, Any],
    *,
    conversation_id: str,
    source_turn_id: str,
    user_id: str,
    secret: str,
    union_id: str | None = None,
    ttl_seconds: int = 600,
) -> str:
    """签发短时选择 token；调用方必须先确认 candidate 来自真实检索结果。"""
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds 必须为正数")
    now = int(time.time())
    payload = {
        "v": _TOKEN_VERSION,
        "conversation_id": conversation_id,
        "source_turn_id": source_turn_id,
        "feature_key": candidate["feature_key"],
        "resource_id": candidate.get("resource_id"),
        "status": candidate.get("status"),
        "candidate_digest": candidate_digest(candidate),
        "user_id": user_id,
        "union_id": union_id,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    body = _b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signature = hmac.new(_signing_key(secret), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64encode(signature)}"


def verify_selection_token(
    token: str,
    *,
    secret: str,
    conversation_id: str,
    user_id: str,
    union_id: str | None = None,
) -> SelectionTokenClaims:
    """校验签名、有效期、会话和用户绑定；失败抛出稳定业务错误。"""
    try:
        body, signature = token.split(".", 1)
        expected = hmac.new(
            _signing_key(secret), body.encode("ascii"), hashlib.sha256
        ).digest()
        supplied = _b64decode(signature)
        if not secrets.compare_digest(expected, supplied):
            raise FeatureSelectionError(
                "FEATURE_SELECTION_TOKEN_INVALID", "特征选择已失效，请重新提问"
            )
        payload = json.loads(_b64decode(body).decode("utf-8"))
    except FeatureSelectionError:
        raise
    except Exception as exc:  # noqa: BLE001 - 不区分篡改/畸形，避免给攻击者细节
        raise FeatureSelectionError(
            "FEATURE_SELECTION_TOKEN_INVALID", "特征选择已失效，请重新提问"
        ) from exc

    if not isinstance(payload, dict) or payload.get("v") != _TOKEN_VERSION:
        raise FeatureSelectionError(
            "FEATURE_SELECTION_TOKEN_INVALID", "特征选择版本不受支持，请重新提问"
        )
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int):
        raise FeatureSelectionError(
            "FEATURE_SELECTION_TOKEN_INVALID", "特征选择已失效，请重新提问"
        )
    if exp < int(time.time()):
        raise FeatureSelectionError(
            "FEATURE_SELECTION_TOKEN_EXPIRED", "特征选择已过期，请重新提问"
        )

    token_conversation = str(payload.get("conversation_id") or "")
    token_user = str(payload.get("user_id") or "")
    token_union = payload.get("union_id")
    if token_union is not None and not isinstance(token_union, str):
        raise FeatureSelectionError(
            "FEATURE_SELECTION_TOKEN_INVALID", "特征选择内容不完整，请重新提问"
        )
    if not secrets.compare_digest(token_conversation, conversation_id):
        raise FeatureSelectionError(
            "FEATURE_SELECTION_CONVERSATION_MISMATCH",
            "该特征选择不属于当前会话",
            status_code=403,
        )
    if token_union and union_id:
        # 两边都有 union 时优先使用跨应用稳定身份。
        identity_matches = secrets.compare_digest(token_union, union_id)
    else:
        # 旧卡片/回调缺少 union 时仍可按同一应用的 open_id 校验。
        identity_matches = secrets.compare_digest(token_user, user_id)
    if not identity_matches:
        raise FeatureSelectionError(
            "FEATURE_SELECTION_USER_MISMATCH",
            "只能由原提问人选择特征",
            status_code=403,
        )

    feature_key = str(payload.get("feature_key") or "")
    source_turn_id = str(payload.get("source_turn_id") or "")
    digest = str(payload.get("candidate_digest") or "")
    resource_id = payload.get("resource_id")
    status = payload.get("status")
    if (
        not feature_key
        or not source_turn_id
        or not digest
        or len(digest) != 64
        or (resource_id is not None and not isinstance(resource_id, str))
        # 状态冲突由 Driver 展开为各真实状态选项，token 里只会出现真实状态；
        # 允许 CONFLICT 会让 token 携带 AgentRequest 契约不接受的值。
        or status not in (None, "ACTIVE", "DEPRECATED", "UNKNOWN")
    ):
        raise FeatureSelectionError(
            "FEATURE_SELECTION_TOKEN_INVALID", "特征选择内容不完整，请重新提问"
        )
    return SelectionTokenClaims(
        conversation_id=token_conversation,
        source_turn_id=source_turn_id,
        feature_key=feature_key,
        resource_id=resource_id or None,
        status=status,
        candidate_digest=digest,
        user_id=token_user,
        union_id=token_union or None,
    )
