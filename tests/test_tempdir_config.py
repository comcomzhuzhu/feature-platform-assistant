from pathlib import Path
import os
import subprocess
import sys
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TMP_DIR = PROJECT_ROOT / "qoder" / "tmp"


def test_python_tempdir_is_project_local() -> None:
    assert Path(tempfile.gettempdir()).resolve() == EXPECTED_TMP_DIR.resolve()
    assert Path(os.environ["TMP"]).resolve() == EXPECTED_TMP_DIR.resolve()
    assert Path(os.environ["TEMP"]).resolve() == EXPECTED_TMP_DIR.resolve()
    assert Path(os.environ["TMPDIR"]).resolve() == EXPECTED_TMP_DIR.resolve()


def test_named_temporary_file_uses_project_tempdir() -> None:
    with tempfile.NamedTemporaryFile() as handle:
        assert Path(handle.name).parent.resolve() == EXPECTED_TMP_DIR.resolve()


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
