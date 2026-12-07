"""项目内临时目录 hook：验证 ``sitecustomize.py`` 的配置逻辑。

不依赖当前解释器是否已安装 ``qoder/install_tempdir_hook.py`` 的加载器：
每个用例在子进程里显式执行根目录 ``sitecustomize.py`` 后再断言，
因此本地（已装 hook）与 CI（未装 hook）行为一致。
"""

import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TMP_DIR = PROJECT_ROOT / "qoder" / "tmp"

# 子进程 cwd 必须是项目根：hook 只在 cwd 等于项目根时生效。
_PROBE = """
import json
import os
import runpy
import tempfile
from pathlib import Path

runpy.run_path(str(Path.cwd() / "sitecustomize.py"))
with tempfile.NamedTemporaryFile() as handle:
    print(json.dumps({
        "gettempdir": tempfile.gettempdir(),
        "TMP": os.environ.get("TMP", ""),
        "TEMP": os.environ.get("TEMP", ""),
        "TMPDIR": os.environ.get("TMPDIR", ""),
        "named_parent": str(Path(handle.name).parent),
    }))
"""


def _probe() -> dict[str, str]:
    """在干净子进程中加载 hook，返回四个临时目录入口与真实临时文件位置。"""
    result = subprocess.run(
        [sys.executable, "-c", _PROBE],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_hook_points_all_temp_envs_to_project_tmp() -> None:
    payload = _probe()

    for key in ("gettempdir", "TMP", "TEMP", "TMPDIR"):
        assert Path(payload[key]).resolve() == EXPECTED_TMP_DIR.resolve(), key


def test_named_temporary_file_uses_project_tempdir() -> None:
    payload = _probe()

    assert Path(payload["named_parent"]).resolve() == EXPECTED_TMP_DIR.resolve()


def test_test_database_tempdir_removed_on_exit() -> None:
    """conftest 的临时库目录在解释器退出时兜底清理，不依赖夹具 teardown。"""
    result = subprocess.run(
        [sys.executable, "-c", "import tests.conftest as c; print(c._TMP_DIR)"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert not Path(result.stdout.strip().splitlines()[-1]).exists()
