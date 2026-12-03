"""启动入口。

    python -m feature_assistant.main
或：
    uvicorn feature_assistant.app:app --host 127.0.0.1 --port 8000
"""

import uvicorn

from feature_assistant.app import app
from feature_assistant.common.settings import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(app, host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    main()
