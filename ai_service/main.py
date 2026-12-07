"""AI-Service 进程入口。"""

from __future__ import annotations

import uvicorn

from ai_service.settings import get_ai_settings


def main() -> None:
    settings = get_ai_settings()
    if settings.app_env == "production" and not settings.internal_service_token:
        raise RuntimeError("生产环境必须配置 INTERNAL_SERVICE_TOKEN")
    uvicorn.run(
        "ai_service.app:app",
        host=settings.ai_service_host,
        port=settings.ai_service_port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
