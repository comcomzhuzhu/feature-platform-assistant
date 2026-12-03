"""项目内 Python 临时目录配置。"""

import os
from pathlib import Path
import tempfile

_PROJECT_ROOT = Path(__file__).resolve().parent
_PROJECT_TMP_DIR = _PROJECT_ROOT / "qoder" / "tmp"


def configure_project_tempdir() -> None:
    """在项目根目录启动 Python 时，将临时文件固定到 qoder/tmp。"""
    if Path.cwd().resolve() != _PROJECT_ROOT:
        return
    _PROJECT_TMP_DIR.mkdir(parents=True, exist_ok=True)
    temp_dir = str(_PROJECT_TMP_DIR)
    os.environ["TMP"] = temp_dir
    os.environ["TEMP"] = temp_dir
    os.environ["TMPDIR"] = temp_dir
    tempfile.tempdir = temp_dir


configure_project_tempdir()
