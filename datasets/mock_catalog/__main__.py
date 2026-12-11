"""启动 mock 权威目录：``python -m datasets.mock_catalog``。"""

from __future__ import annotations

import argparse
import os

import uvicorn

from datasets.mock_catalog.app import create_app
from datasets.mock_catalog.data import MOCK_SNAPSHOT_VERSION, load_entries


def main() -> int:
    parser = argparse.ArgumentParser(description="mock 权威特征目录")
    parser.add_argument(
        "--host", default=os.getenv("MOCK_CATALOG_HOST", "127.0.0.1")
    )
    parser.add_argument(
        "--port", type=int, default=int(os.getenv("MOCK_CATALOG_PORT", "8010"))
    )
    parser.add_argument("--snapshot-version", default=MOCK_SNAPSHOT_VERSION)
    parser.add_argument(
        "--token",
        default=os.getenv("MOCK_CATALOG_TOKEN", ""),
        help="非空时要求 Authorization: Bearer <token>",
    )
    args = parser.parse_args()

    app = create_app(
        load_entries(),
        snapshot_version=args.snapshot_version,
        token=args.token,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
