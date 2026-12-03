"""身份解析（占位实现）。

当前仅支持本地开发身份：
- dev_header：读取 X-User-Id 请求头，缺省使用 DEV_USER_ID；
- disabled：固定使用 DEV_USER_ID。

生产替换点：在这里接入公司 SSO / JWT / 网关透传身份，
并在此处完成角色（算法、产品、管理员）映射；路由层无需改动。
"""

from feature_assistant.common.errors import AppError
from feature_assistant.schemas import CurrentUser


def resolve_current_user(
    *,
    x_user_id: str | None,
    default_user_id: str,
) -> CurrentUser:
    user_id = (x_user_id or default_user_id).strip()
    if not user_id:
        raise AppError("缺少用户身份", status_code=401)
    return CurrentUser(user_id=user_id)
