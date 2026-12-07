"""候选选择 token 的签名、过期、身份绑定与篡改测试。"""

import time

import pytest

from feature_assistant.services.feature_selection import (
    FeatureSelectionError,
    candidate_digest,
    issue_selection_token,
    selection_request_ref,
    verify_selection_token,
)

SECRET = "unit-test-secret"
CANDIDATE = {
    "feature_key": "derived:profile:user_gender",
    "resource_id": "table_a",
    "feature_id": "",
    "display_name": "用户性别",
    "feature_name": "user_gender",
    "domain": "profile",
    "owner": "owner_a",
    "status": "ACTIVE",
}


def _token(**overrides) -> str:
    values = {
        "conversation_id": "conv_1",
        "source_turn_id": "turn_clarify",
        "user_id": "user_a",
        "secret": SECRET,
        "ttl_seconds": 600,
    }
    values.update(overrides)
    return issue_selection_token(CANDIDATE, **values)


def test_valid_token_and_stable_idempotency_ref() -> None:
    token = _token()
    claims = verify_selection_token(
        token, secret=SECRET, conversation_id="conv_1", user_id="user_a"
    )
    assert claims.feature_key == CANDIDATE["feature_key"]
    assert claims.resource_id == "table_a"
    assert claims.source_turn_id == "turn_clarify"
    assert claims.candidate_digest == candidate_digest(CANDIDATE)
    assert selection_request_ref(token) == selection_request_ref(token)
    assert token not in selection_request_ref(token)


@pytest.mark.parametrize(
    ("case", "kwargs", "verify_kwargs", "code"),
    [
        (
            "forged",
            {},
            {"token": _token()[:-2] + "xx"},
            "FEATURE_SELECTION_TOKEN_INVALID",
        ),
        (
            "wrong_secret",
            {"secret": "other-secret"},
            {},
            "FEATURE_SELECTION_TOKEN_INVALID",
        ),
        (
            "conversation",
            {},
            {"conversation_id": "conv_2"},
            "FEATURE_SELECTION_CONVERSATION_MISMATCH",
        ),
        (
            "user",
            {},
            {"user_id": "user_b"},
            "FEATURE_SELECTION_USER_MISMATCH",
        ),
    ],
)
def test_invalid_or_mismatched_tokens_are_rejected(
    case: str, kwargs: dict, verify_kwargs: dict, code: str
) -> None:
    token = verify_kwargs.pop("token", _token(**kwargs))
    with pytest.raises(FeatureSelectionError) as caught:
        verify_selection_token(
            token,
            secret=SECRET,
            conversation_id=verify_kwargs.get("conversation_id", "conv_1"),
            user_id=verify_kwargs.get("user_id", "user_a"),
        )
    assert caught.value.code == code


def test_expired_token_is_rejected(monkeypatch) -> None:
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() - 1200)
    token = _token(ttl_seconds=60)
    monkeypatch.undo()
    with pytest.raises(FeatureSelectionError) as caught:
        verify_selection_token(
            token, secret=SECRET, conversation_id="conv_1", user_id="user_a"
        )
    assert caught.value.code == "FEATURE_SELECTION_TOKEN_EXPIRED"


def test_union_identity_is_preferred_when_available() -> None:
    token = _token(user_id="ou_owner", union_id="on_union_a")
    claims = verify_selection_token(
        token,
        secret=SECRET,
        conversation_id="conv_1",
        user_id="ou_owner",
        union_id="on_union_a",
    )
    assert claims.union_id == "on_union_a"
    with pytest.raises(FeatureSelectionError) as caught:
        verify_selection_token(
            token,
            secret=SECRET,
            conversation_id="conv_1",
            user_id="ou_owner",
            union_id="on_union_b",
        )
    assert caught.value.code == "FEATURE_SELECTION_USER_MISMATCH"


def test_empty_secret_fails_closed() -> None:
    with pytest.raises(FeatureSelectionError) as caught:
        verify_selection_token(
            "abc.def", secret="", conversation_id="conv_1", user_id="user_a"
        )
    assert caught.value.code == "FEATURE_SELECTION_NOT_CONFIGURED"
    assert caught.value.status_code == 503
