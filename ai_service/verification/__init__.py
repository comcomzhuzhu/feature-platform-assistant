"""校验层（R5）：claims × evidence 判定。

不得承担：生成用户可见文案、触发第二次生成。
"""

from ai_service.verification.existence_gate import has_unverified_existence_assertion
from ai_service.verification.verifier import ClaimVerifier, VerificationCode

__all__ = [
    "ClaimVerifier",
    "VerificationCode",
    "has_unverified_existence_assertion",
]
